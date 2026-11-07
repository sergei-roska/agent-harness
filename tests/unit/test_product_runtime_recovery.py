from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any, cast

from agent_harness.contracts.execution import TaskRecord
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.core.product_runner_types import RecoveryOutcome
from agent_harness.runtime import product_recovery
from agent_harness.runtime.product_recovery import (
    ProductRecoveryAssessment,
    _scan_bindings,
    recover_abandoned_product_generation,
)
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.runtime_control import (
    RecoverAbandoned,
    RuntimeControlHead,
    RuntimeControlWriteRequest,
)
from agent_harness.state.tasks import StoredTaskRecord, TaskKey, TaskPage, TaskPageCursor

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_CREATED_AT_US = int(_NOW.timestamp() * 1_000_000)


def _record(project_id: str, task_id: str) -> StoredTaskRecord:
    return StoredTaskRecord(
        storage_revision=1,
        task=TaskRecord(
            task_id=task_id,
            project_id=project_id,
            snapshot_id="snapshot.one",
            goal="Recover interrupted work",
            state="PENDING",
            created_at=_NOW,
            updated_at=_NOW,
            runner_kind="PRODUCT",
        ),
    )


def _cursor(project_id: str, task_id: str) -> TaskPageCursor:
    return TaskPageCursor(
        project_id=project_id,
        created_at_us=_CREATED_AT_US,
        task_id=task_id,
    )


class _PageStore:
    def __init__(self, pages: dict[TaskPageCursor | None, TaskPage | Exception]) -> None:
        self.pages = pages
        self.calls: list[TaskPageCursor | None] = []

    def list_project_tasks(
        self, project_id: str, *, after: TaskPageCursor | None, page_size: int
    ) -> TaskPage:
        assert page_size == 128
        self.calls.append(after)
        result = self.pages[after]
        if isinstance(result, Exception):
            raise result
        return result


class _RecoveryOnlyRunner:
    def __init__(self, project_id: str, task_ids: list[str]) -> None:
        self.project_id = project_id
        self.role_id = "role.developer"
        self.task_ids = task_ids

    async def recover(self, key: TaskKey) -> RecoveryOutcome:
        assert key.project_id == self.project_id
        self.task_ids.append(key.task_id)
        return RecoveryOutcome(status="READY", task_state="PENDING")

    async def run(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan called forward run")

    async def due_quota_waits(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan observed quota waits")

    async def visit_due_quota_wait(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan visited a quota wait")


def _binding(
    project_id: str,
    store: _PageStore,
    task_ids: list[str],
) -> ProductProjectBinding:
    return ProductProjectBinding(
        project_id=project_id,
        role_id="role.developer",
        task_store=store,  # type: ignore[arg-type]
        runner=_RecoveryOnlyRunner(project_id, task_ids),
    )


def test_recovery_scan_reads_every_page_from_each_project_without_forward_calls() -> None:
    alpha_one = _record("project.alpha", "task.alpha.one")
    alpha_two = _record("project.alpha", "task.alpha.two")
    beta_one = _record("project.beta", "task.beta.one")
    alpha_cursor = _cursor("project.alpha", "task.alpha.one")
    alpha_pages = _PageStore(
        {
            None: TaskPage(items=(alpha_one,), next_cursor=alpha_cursor),
            alpha_cursor: TaskPage(items=(alpha_two,)),
        }
    )
    beta_pages = _PageStore({None: TaskPage(items=(beta_one,))})
    visited: list[str] = []

    result = asyncio.run(
        _scan_bindings(
            (
                _binding("project.alpha", alpha_pages, visited),
                _binding("project.beta", beta_pages, visited),
            )
        )
    )

    assert result == ProductRecoveryAssessment("READY", task_count=3)
    assert alpha_pages.calls == [None, alpha_cursor]
    assert beta_pages.calls == [None]
    assert visited == ["task.alpha.one", "task.alpha.two", "task.beta.one"]


def test_recovery_scan_page_failure_is_globally_unsafe() -> None:
    cursor = _cursor("project.alpha", "task.alpha.one")
    store = _PageStore(
        {
            None: TaskPage(
                items=(_record("project.alpha", "task.alpha.one"),),
                next_cursor=cursor,
            ),
            cursor: RuntimeError("page unavailable"),
        }
    )
    visited: list[str] = []

    result = asyncio.run(_scan_bindings((_binding("project.alpha", store, visited),)))

    assert result.status == "GLOBAL_UNSAFE"
    assert store.calls == [None, cursor]
    assert visited == ["task.alpha.one"]


def test_recovery_scan_rejects_nonadvancing_cursor() -> None:
    first = _record("project.alpha", "task.alpha.two")
    second = _record("project.alpha", "task.alpha.one")
    first_cursor = _cursor("project.alpha", "task.alpha.two")
    second_cursor = _cursor("project.alpha", "task.alpha.one")
    store = _PageStore(
        {
            None: TaskPage(items=(first,), next_cursor=first_cursor),
            first_cursor: TaskPage(items=(second,), next_cursor=second_cursor),
        }
    )
    visited: list[str] = []

    result = asyncio.run(_scan_bindings((_binding("project.alpha", store, visited),)))

    assert result.status == "GLOBAL_UNSAFE"
    assert visited == ["task.alpha.two"]


def _owner(execution_basis: str | None) -> RuntimeOwnerRecord:
    return RuntimeOwnerRecord(
        identity=RuntimeOwnerIdentity(
            runtime_id="runtime.test", generation=1, owner_token="a" * 64
        ),
        process=LocalProcessIdentity(
            boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=100, start_time_ticks=1
        ),
        state="RUNNING",
        created_at=_NOW,
        updated_at=_NOW,
        resource_digest="b" * 64,
        execution_basis=execution_basis,  # type: ignore[arg-type]
    )


class _RecoveryControl:
    def __init__(self, owner: RuntimeOwnerRecord) -> None:
        self.head = RuntimeControlHead(
            runtime_id="runtime.test", revision=4, last_generation=1, owner=owner
        )
        self.writes: list[RuntimeControlWriteRequest] = []

    def get_head(self) -> RuntimeControlHead:
        return self.head

    def apply(self, request: RuntimeControlWriteRequest) -> None:
        operation = request.operation
        assert isinstance(operation, RecoverAbandoned)
        self.writes.append(request)
        prior_owner = self.head.owner
        assert prior_owner is not None
        self.head = self.head.model_copy(
            update={
                "revision": self.head.revision + 1,
                "recovery_only": True,
                "owner": prior_owner.model_copy(
                    update={
                        "state": operation.state,
                        "updated_at": _NOW,
                        "finished_at": _NOW if operation.state == "FAILED" else None,
                        "reason": operation.reason,
                    }
                ),
            }
        )


def _resources(
    owner: RuntimeOwnerRecord, *, capsule_failure: bool = False
) -> tuple[Any, _RecoveryControl, list[str]]:
    control = _RecoveryControl(owner)
    validations: list[str] = []

    def validate_capsule(generation: int, digest: str | None) -> None:
        assert generation == owner.identity.generation
        assert digest == owner.provider_recovery_capsule_digest
        validations.append("capsule")
        if capsule_failure:
            raise ValueError("retained capsule invalid")

    resources = type(
        "Resources",
        (),
        {
            "paths": type("Paths", (), {"state_root": "/tmp"})(),
            "root_device": 1,
            "root_inode": 2,
            "control": control,
            "validate": lambda _self: None,
            "validate_retained_provider_recovery_capsule": (
                lambda _self, generation, digest: validate_capsule(generation, digest)
            ),
        },
    )()
    return resources, control, validations


def test_legacy_owner_without_execution_basis_stays_fenced_before_mutation(
    monkeypatch: Any,
) -> None:
    resources, control, validations = _resources(_owner(None))
    lock = type("OwnerLock", (), {"validate_for_root": lambda *_args: None})()

    async def fail_scan(*_args: Any) -> Any:
        raise AssertionError("legacy owner must not be scanned")

    monkeypatch.setattr(product_recovery, "_scan_projects", fail_scan)
    result = recover_abandoned_product_generation(
        resources, lock, expected_resource_digest="b" * 64
    )

    assert result.status == "GLOBAL_UNSAFE"
    assert "basis" in result.detail
    assert control.writes == []
    assert validations == []


def test_digestless_fixed_fake_recovery_uses_proof_and_retains_basis_in_both_writes(
    monkeypatch: Any,
) -> None:
    owner = _owner("FIXED_FAKE_V1")
    resources, control, validations = _resources(owner)
    lock = type("OwnerLock", (), {"validate_for_root": lambda *_args: None})()
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda _identity: type("Observation", (), {"status": "ABSENT"})(),
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: owner.process.model_copy(update={"pid": 101}),
    )
    proofs: list[str] = []

    async def scan(_resources: Any, boundary: Any) -> ProductRecoveryAssessment:
        proof = await boundary("profile.codex")
        assert proof.empty is True
        proofs.append(proof.detail)
        return ProductRecoveryAssessment("SAFELY_PARKED", task_count=1, parked_count=1)

    monkeypatch.setattr(product_recovery, "_scan_projects", scan)
    result = recover_abandoned_product_generation(
        resources, lock, expected_resource_digest="b" * 64
    )

    assert result.status == "SAFELY_PARKED"
    assert validations == ["capsule"]
    assert proofs == ["FIXED_FAKE_V1 launches no provider process"]
    assert len(control.writes) == 2
    operations = [cast(RecoverAbandoned, item.operation) for item in control.writes]
    assert [item.execution_basis for item in operations] == [
        "FIXED_FAKE_V1",
        "FIXED_FAKE_V1",
    ]
    assert [item.provider_recovery_capsule_digest for item in operations] == [
        None,
        None,
    ]


def test_marked_owner_with_invalid_retained_capsule_stays_unmodified_before_scan(
    monkeypatch: Any,
) -> None:
    owner = _owner("FIXED_FAKE_V1").model_copy(
        update={"provider_recovery_capsule_digest": "c" * 64}
    )
    resources, control, validations = _resources(owner, capsule_failure=True)
    lock = type("OwnerLock", (), {"validate_for_root": lambda *_args: None})()

    async def fail_scan(*_args: Any) -> Any:
        raise AssertionError("invalid retained capsule must block scan")

    monkeypatch.setattr(product_recovery, "_scan_projects", fail_scan)
    result = recover_abandoned_product_generation(
        resources, lock, expected_resource_digest="b" * 64
    )

    assert result.status == "GLOBAL_UNSAFE"
    assert "capsule" in result.detail
    assert validations == ["capsule"]
    assert control.writes == []
