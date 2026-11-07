from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from product_runner_support import GLOBAL, PROJECT, ROLE, make_env, raw_git, submit
from recovery_support import ProcessDied

from agent_harness.contracts import AccountProfile, AgentDefinition
from agent_harness.contracts.execution import TaskRecord
from agent_harness.contracts.providers import CapabilitySet, ProviderIdentity
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.core.product_runner_types import BoundaryProof, RecoveryOutcome
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.workspaces import workspace_ref
from agent_harness.runtime import product_recovery
from agent_harness.runtime.product_recovery import (
    ProductRecoveryAssessment,
    _scan_bindings,
    recover_abandoned_product_generation,
)
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile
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


def _interrupted_generation(
    tmp_path: Any, *, foreign_provider: bool
) -> tuple[Any, Any, _RecoveryControl, Any, Any]:
    env = make_env(tmp_path)
    snapshot_id = "snapshot.runner"
    adapter_factory = None
    if foreign_provider:
        env.catalog.put_profile(
            CatalogProfile(
                settings_revision=1,
                profile=AccountProfile(
                    profile_id="profile.codex",
                    revision=1,
                    name="Codex profile",
                    provider_id="provider.codex",
                ),
                profiles_root_ref="/var/lib/harness-test/codex",
                enabled=True,
            ),
            None,
        )
        env.catalog.put_agent(
            CatalogAgent(
                agent=AgentDefinition(
                    agent_id="agent.codex",
                    revision=1,
                    name="Codex Agent",
                    role_id=ROLE,
                    role_revision=1,
                    provider_id="provider.codex",
                    profile_id="profile.codex",
                ),
                status="PRODUCT",
            ),
            None,
        )
        snapshot_id = "snapshot.codex"
        build_product_snapshot(
            env.catalog,
            env.configuration_store,
            project_id=PROJECT,
            agent_ids=("agent.codex",),
            global_instructions=GLOBAL,
            snapshot_id=snapshot_id,
            created_at=_NOW,
        )
        codex_identity = ProviderIdentity(
            provider_id="provider.codex",
            adapter_id="adapter.codex",
            adapter_version="1.0.0",
        )

        def codex_factory(context: Any) -> Any:
            adapter = env.scripted(raise_error=ProcessDied())(context)
            adapter._capabilities = cast(CapabilitySet, adapter.capabilities).model_copy(
                update={"provider": codex_identity}
            )
            return adapter

        adapter_factory = codex_factory

    async def dispatch_attempt() -> None:
        await submit(env, snapshot_id=snapshot_id)
        factory = adapter_factory
        runner = env.new_runner(
            adapter_factory=(
                factory
                if factory is not None
                else lambda context: env.scripted(raise_error=ProcessDied())(context)
            )
        )
        try:
            await runner.run(env.key())
        except ProcessDied:
            return
        raise AssertionError("the scripted adapter did not interrupt its dispatched Attempt")

    asyncio.run(dispatch_attempt())
    bundle = env.bundle()
    assert len(bundle.attempts) == 1 and bundle.attempts[0].reconciliation is None
    owner = _owner("FIXED_FAKE_V1")
    resources, control, _validations = _resources(owner)
    resources.paths = SimpleNamespace(state_root=env.state_root)
    resources.tasks = env.task_store
    resources.configuration = env.configuration_store
    resources.execution = env.execution_store
    resources.invocations = env.invocation_store
    resources.artifacts = env.content_store
    resources.catalog = env.catalog
    resources.bindings = (
        ProductProjectBinding(
            project_id=PROJECT,
            role_id=ROLE,
            task_store=env.task_store,
            runner=env.runner,
        ),
    )
    resources.workspace_managers = (env.workspaces,)
    return env, resources, control, owner, bundle


def _recover_interrupted_generation(
    monkeypatch: Any,
    resources: Any,
    owner: RuntimeOwnerRecord,
    *,
    process_boundary: Any = None,
) -> ProductRecoveryAssessment:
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
    return recover_abandoned_product_generation(
        resources,
        lock,
        expected_resource_digest="b" * 64,
        process_boundary=process_boundary,
    )


def test_fixed_fake_automatic_proof_does_not_reconcile_codex_invocation(
    tmp_path: Any, monkeypatch: Any
) -> None:
    env, resources, control, owner, bundle_before = _interrupted_generation(
        tmp_path, foreign_provider=True
    )
    task_before = env.task_store.get_task(env.key())
    assert task_before is not None
    workspace = env.workspaces.resolve(workspace_ref("task.one"))
    workspace_head_before = raw_git(workspace, "rev-parse", "HEAD").strip()

    result = _recover_interrupted_generation(monkeypatch, resources, owner)

    assert result.status == "GLOBAL_UNSAFE"
    assert env.bundle() == bundle_before
    task_after = env.task_store.get_task(env.key())
    assert task_after == task_before
    assert env.bundle().attempts[0].reconciliation is None
    assert raw_git(workspace, "rev-parse", "HEAD").strip() == workspace_head_before
    assert len(control.writes) == 1
    assert control.head.owner is not None
    assert control.head.owner.state == "RECOVERY_REQUIRED"
    assert control.head.recovery_only is True


def test_fixed_fake_automatic_proof_reconciles_valid_fake_invocation(
    tmp_path: Any, monkeypatch: Any
) -> None:
    env, resources, control, owner, _bundle_before = _interrupted_generation(
        tmp_path, foreign_provider=False
    )

    result = _recover_interrupted_generation(monkeypatch, resources, owner)

    assert result.status == "READY"
    reconciliation = env.bundle().attempts[0].reconciliation
    assert reconciliation is not None and reconciliation.actor_kind == "RUNNER"
    assert len(control.writes) == 2
    assert control.head.owner is not None and control.head.owner.state == "FAILED"
    assert control.head.recovery_only is True


def test_injected_process_boundary_keeps_existing_foreign_invocation_path(
    tmp_path: Any, monkeypatch: Any
) -> None:
    env, resources, control, owner, _bundle_before = _interrupted_generation(
        tmp_path, foreign_provider=True
    )
    calls: list[str] = []

    async def boundary(profile_id: str) -> BoundaryProof:
        calls.append(profile_id)
        return BoundaryProof(empty=True, detail="injected test proof")

    result = _recover_interrupted_generation(
        monkeypatch, resources, owner, process_boundary=boundary
    )

    assert result.status == "READY"
    assert calls == ["profile.codex"]
    assert env.bundle().attempts[0].reconciliation is not None
    assert len(control.writes) == 2
    assert control.head.owner is not None and control.head.owner.state == "FAILED"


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
        effective_boundary = boundary or product_recovery._fixed_fake_process_boundary
        proof = await effective_boundary("profile.codex")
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
