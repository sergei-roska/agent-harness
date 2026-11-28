from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from product_runner_support import ROLE, make_env, submit

from agent_harness.contracts.execution import RunScope
from agent_harness.control_plane import operator
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import ProductTaskSubmissionService
from agent_harness.core.product_projection import ProductProjection
from agent_harness.core.product_runner import ProductRunner
from agent_harness.runtime import product_attempt_reconciliation as reconciliation
from agent_harness.runtime import product_process_use_generations as generations
from agent_harness.state.tasks import TaskKey


def test_process_bound_unknown_attempt_reconciles_through_fake_systemd_and_real_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command consumes exact process-use evidence before recording the user decision."""
    from contextlib import asynccontextmanager

    from agent_harness.contracts.providers import ProviderIdentity
    from agent_harness.providers import FakeProviderAdapter

    monkeypatch.setattr(
        FakeProviderAdapter,
        "identity",
        ProviderIdentity(
            provider_id="provider.codex",
            adapter_id="adapter.fixture-codex",
            adapter_version="1.0.0-fixture.1",
        ),
    )
    env = make_env(tmp_path)
    asyncio.run(submit(env))
    env.factory_queue.append(env.fake("UNKNOWN_OUTCOME"))
    outcome = asyncio.run(env.runner.run(env.key()))
    assert outcome.status == "RECOVERING"
    attempt = env.bundle().attempts[0]
    invocation = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, attempt.attempt_id
    )
    assert invocation is not None

    owner = SimpleNamespace(
        state="STOPPED",
        execution_basis="CODEX_PROCESS_BOUND_V1",
        provider_recovery_capsule_digest="a" * 64,
        identity=SimpleNamespace(runtime_id="runtime.one", generation=7),
        process=SimpleNamespace(boot_id="same-boot"),
    )
    monkeypatch.setattr(reconciliation, "read_current_boot_id", lambda: "same-boot", raising=False)
    control_head = SimpleNamespace(owner=owner, recovery_only=False, runtime_id="runtime.one")
    process_use_id = "codex.process-use." + "b" * 32

    class FakeIntent:
        invocation_key: Any
        process_use_id: str
        unit_name: str
        profile_id: str

    intent = FakeIntent()
    intent.profile_id = "profile.alpha"
    intent.invocation_key = invocation.key
    intent.process_use_id = process_use_id
    intent.unit_name = "harness-profile-alpha-attempt.scope"
    record = SimpleNamespace(
        intent=SimpleNamespace(
            runtime_id="runtime.one",
            owner_generation=7,
            capsule_digest="a" * 64,
            intent_payload=b"fixture intent",
        ),
        events=(SimpleNamespace(event_kind="PROVEN_EMPTY", sequence=1, event_digest="c" * 64),),
    )

    class FakeInvocations:
        def __getattr__(self, name: str) -> Any:
            return getattr(env.invocation_store, name)

        def get_process_use(self, requested_id: str) -> object | None:
            return record if requested_id == process_use_id else None

        def list_process_uses(self, _runtime: str, generation: int, **_kwargs: Any) -> object:
            return SimpleNamespace(records=(record,) if generation == 7 else (), next_cursor=None)

    class FakeProfileLock:
        def revalidate(self) -> None:
            return None

    class FakeRecoverySession:
        journal_records = (record,)
        profile_lock = FakeProfileLock()

    @asynccontextmanager
    async def fake_systemd_recovery(*_args: Any, **kwargs: Any) -> Any:
        """Model a stopped exact unit and durable PROVEN_EMPTY journal result."""
        async with kwargs["recovery_fence"]:
            accepted = await kwargs["_locked_result_consumer"](
                SimpleNamespace(
                    recovered_process_use_ids=(process_use_id,),
                    already_proven_empty_ids=(),
                ),
                FakeRecoverySession.profile_lock,
            )
            assert accepted is True
            yield FakeRecoverySession()

    class FakeCapsule:
        profiles = (SimpleNamespace(profile_id="profile.alpha"),)

    class FakeOwnerLock:
        def __init__(self, _root: Path, *, existing_only: bool) -> None:
            assert existing_only is True

        def __enter__(self) -> FakeOwnerLock:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def validate_for_root(self, *_args: object) -> None:
            return None

    resources = SimpleNamespace(
        paths=SimpleNamespace(state_root=env.state_root),
        root_device=1,
        root_inode=2,
        control=SimpleNamespace(get_head=lambda: control_head),
        tasks=env.task_store,
        bindings=(SimpleNamespace(project_id=env.key().project_id, role_id=ROLE),),
        workspace_managers=(env.workspaces,),
        configuration=env.configuration_store,
        execution=env.execution_store,
        invocations=FakeInvocations(),
        artifacts=env.content_store,
        catalog=env.catalog,
        validate=lambda: None,
        validate_retained_provider_recovery_capsule=lambda *_args: None,
    )

    monkeypatch.setattr(reconciliation, "LocalOwnerLock", FakeOwnerLock)
    monkeypatch.setattr(
        reconciliation,
        "ProductProviderRuntimeConfigurationLoader",
        lambda _root: SimpleNamespace(load=lambda: SimpleNamespace(launch_digest="fixture")),
    )

    class FakeFactory:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            return None

        def open_existing(self) -> Any:
            return resources

    monkeypatch.setattr(reconciliation, "ProductRuntimeResourceFactory", FakeFactory)
    monkeypatch.setattr(reconciliation, "RecoveryCapsuleV2", FakeCapsule)
    monkeypatch.setattr(
        reconciliation,
        "load_recovery_capsule",
        lambda *_args, **_kwargs: FakeCapsule(),
    )
    monkeypatch.setattr(reconciliation, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(generations, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(reconciliation, "decode_process_use_intent_v2", lambda *_args: intent)
    monkeypatch.setattr(generations, "decode_process_use_intent_v2", lambda *_args: intent)
    monkeypatch.setattr(reconciliation, "TaskAttemptProcessUseIntentV2", FakeIntent)
    monkeypatch.setattr(generations, "TaskAttemptProcessUseIntentV2", FakeIntent)
    monkeypatch.setattr(
        reconciliation, "recover_profile_process_use_session", fake_systemd_recovery
    )
    monkeypatch.setattr(
        reconciliation, "observe_process", lambda _identity: SimpleNamespace(status="ABSENT")
    )

    service = ProductTaskSubmissionService(
        resources,
        snapshot_selector=SimpleNamespace(select_snapshot=lambda *_args: None),
        attempt_reconciler=lambda project, task, run, selected, reason: (
            reconciliation.reconcile_product_attempt(
                env.state_root, "runtime.one", project, task, run, selected, reason
            )
        ),
    )
    app = create_app(None, port=8766, product_task_submission_service=service)
    path = (
        f"/api/v1/product/projects/{env.key().project_id}/tasks/{env.key().task_id}"
        f"/attempts/{attempt.attempt_id}/reconcile"
    )
    with TestClient(
        app, base_url="http://127.0.0.1:8766", headers={"X-Agent-Harness": "1"}
    ) as client:
        monkeypatch.setattr(
            reconciliation, "observe_process", lambda _identity: SimpleNamespace(status="PRESENT")
        )
        refused = client.post(
            path, json={"run_id": env.bundle().run.scope.run_id, "reason": "Reviewed"}
        )
        assert refused.status_code == 409
        assert env.bundle().attempts[0].outcome == "UNKNOWN"
        monkeypatch.setattr(
            reconciliation, "observe_process", lambda _identity: SimpleNamespace(status="ABSENT")
        )
        response = client.post(
            path,
            json={
                "run_id": env.bundle().run.scope.run_id,
                "reason": "I reviewed the unknown effect and choose to record it.",
            },
        )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "attempt_id": attempt.attempt_id,
        "outcome": "FAILED",
        "effects": "UNKNOWN",
    }
    updated = env.bundle()
    assert updated.attempts[0].outcome == "FAILED"
    assert updated.attempts[0].reconciliation is not None
    assert updated.attempts[0].reconciliation.actor_kind == "USER"
    assert updated.attempts[0].reconciliation.effects == "UNKNOWN"
    assert env.head().task.state == "RECOVERING"
    assert (
        env.invocation_store.get_invocation_for_attempt(updated.run.scope, attempt.attempt_id)
        == invocation
    )


def test_stopped_fake_owner_reconciliation_is_user_decision_without_run(
    tmp_path: Path, monkeypatch: Any
) -> None:
    root = tmp_path / "product-root"
    root.mkdir(mode=0o700)
    scope = RunScope(project_id="project.one", task_id="task.one", run_id="run.one")
    owner = SimpleNamespace(
        state="STOPPED",
        execution_basis="FIXED_FAKE_V1",
        provider_recovery_capsule_digest=None,
        identity=SimpleNamespace(runtime_id="runtime.one", generation=1),
        process=object(),
    )
    control_head = SimpleNamespace(owner=owner, recovery_only=False)
    stored_task = SimpleNamespace(
        task=SimpleNamespace(runner_kind="PRODUCT", state="RECOVERING"),
        current_run=scope,
    )
    calls: list[tuple[object, str, dict[str, object]]] = []
    projection = ProductProjection(
        scope=scope,
        attempt_id="attempt.one",
        status="RECONCILED",
        attempt_outcome="FAILED",
        step_state="FAILED",
        run_state="RUNNING",
        run_storage_revision=2,
        task_state="RECOVERING",
    )

    class FakeOwnerLock:
        def __init__(self, state_root: Path, *, existing_only: bool) -> None:
            assert state_root == root
            assert existing_only is True

        def __enter__(self) -> FakeOwnerLock:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def validate_for_root(self, *_args: object) -> None:
            return None

    class FakeFactory:
        def __init__(
            self,
            state_root: Path,
            runtime_id: str,
            *,
            expected_provider_runtime_digest: str,
            allow_invocation_migrations: bool,
        ) -> None:
            assert state_root == root
            assert runtime_id == "runtime.one"
            assert expected_provider_runtime_digest == "ABSENT"
            assert allow_invocation_migrations is False

        def open_existing(self) -> Any:
            return resources

    resources = SimpleNamespace(
        paths=SimpleNamespace(state_root=root),
        root_device=1,
        root_inode=2,
        control=SimpleNamespace(get_head=lambda: control_head),
        tasks=SimpleNamespace(get_task=lambda _key: stored_task),
        bindings=(SimpleNamespace(project_id="project.one", role_id="role.one"),),
        workspace_managers=(object(),),
        configuration=object(),
        execution=object(),
        invocations=object(),
        artifacts=object(),
        catalog=object(),
        validate=lambda: None,
    )

    class FakeRunner:
        def __init__(self, **kwargs: object) -> None:
            self.options = kwargs

        async def reconcile_attempt(
            self, key: object, attempt_id: str, **kwargs: object
        ) -> ProductProjection:
            calls.append((key, attempt_id, kwargs))
            return projection

    monkeypatch.setattr(reconciliation, "LocalOwnerLock", FakeOwnerLock)
    monkeypatch.setattr(
        reconciliation,
        "ProductProviderRuntimeConfigurationLoader",
        lambda _root: SimpleNamespace(load=lambda: SimpleNamespace(launch_digest="ABSENT")),
    )
    monkeypatch.setattr(reconciliation, "ProductRuntimeResourceFactory", FakeFactory)
    monkeypatch.setattr(reconciliation, "ProductRunner", FakeRunner)
    monkeypatch.setattr(
        reconciliation,
        "observe_process",
        lambda _identity: SimpleNamespace(status="ABSENT"),
    )

    # This Attempt ID could also be present in the currently retained Run.
    with pytest.raises(reconciliation.ProductAttemptReconciliationError):
        reconciliation.reconcile_product_attempt(
            root, "runtime.one", "project.one", "task.one", "run.other", "attempt.one", "Reviewed"
        )
    assert calls == []

    result = reconciliation.reconcile_product_attempt(
        root,
        "runtime.one",
        "project.one",
        "task.one",
        "run.one",
        "attempt.one",
        "User chose to park",
    )

    assert result == projection
    assert len(calls) == 1
    key, attempt_id, kwargs = calls[0]
    assert key == TaskKey(project_id="project.one", task_id="task.one")
    assert attempt_id == "attempt.one"
    assert kwargs == {
        "actor_kind": "USER",
        "actor_id": "operator.local",
        "reason": "User chose to park",
    }


def test_reconcile_operator_parses_exact_user_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "product-root"
    root.mkdir(mode=0o700)
    request_path = tmp_path / "request.json"
    request_path.write_text(
        json.dumps(
            {
                "project_id": "project.one",
                "task_id": "task.one",
                "run_id": "run.one",
                "attempt_id": "attempt.one",
                "reason": "I have reviewed the unknown effect and choose to record it.",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        operator._ProductAttemptReconcileRequest.model_validate(
            {
                "project_id": "project.one",
                "task_id": "task.one",
                "attempt_id": "attempt.one",
                "reason": "Reviewed",
            }
        )
    captured: list[tuple[object, ...]] = []

    def fake_reconcile(*args: object) -> object:
        captured.append(args)
        return object()

    monkeypatch.setattr(operator, "reconcile_product_attempt", fake_reconcile)
    monkeypatch.setattr(operator, "_json", lambda _model: {"task_state": "RECOVERING"})

    result = operator.main(
        [
            "--state-root",
            str(root),
            "--runtime-id",
            "runtime.one",
            "product-attempt-reconcile",
            "--input",
            str(request_path),
        ]
    )

    assert result == 0
    assert captured == [
        (
            root,
            "runtime.one",
            "project.one",
            "task.one",
            "run.one",
            "attempt.one",
            "I have reviewed the unknown effect and choose to record it.",
        )
    ]
    assert json.loads(capsys.readouterr().out)["data"]["task_state"] == "RECOVERING"


def test_process_bound_reconciliation_constructs_runner_with_generation_lease(
    tmp_path: Path, monkeypatch: Any
) -> None:
    root = tmp_path / "product-root"
    for path in (
        root,
        root / "runner-locks",
        root / "runner-locks" / "project.one",
        root / "runner-quota-waits",
        root / "runner-quota-observation-retries",
    ):
        path.mkdir(mode=0o700)
    scope = RunScope(project_id="project.one", task_id="task.one", run_id="run.one")
    owner = SimpleNamespace(
        state="STOPPED",
        execution_basis="CODEX_PROCESS_BOUND_V1",
        provider_recovery_capsule_digest="a" * 64,
        identity=SimpleNamespace(runtime_id="runtime.one", generation=7),
        process=object(),
    )
    control_head = SimpleNamespace(owner=owner, recovery_only=False, runtime_id="runtime.one")
    stored_task = SimpleNamespace(
        task=SimpleNamespace(runner_kind="PRODUCT", state="RECOVERING"),
        current_run=scope,
    )
    projection = ProductProjection(
        scope=scope,
        attempt_id="attempt.one",
        status="RECONCILED",
        attempt_outcome="FAILED",
        step_state="FAILED",
        run_state="RUNNING",
        run_storage_revision=2,
        task_state="RECOVERING",
    )

    class FakeCapsule:
        profiles = (SimpleNamespace(profile_id="profile.one"),)

    capsule = FakeCapsule()
    observed: list[tuple[str, str, str]] = []

    class FakeOwnerLock:
        def __init__(self, _root: Path, *, existing_only: bool) -> None:
            assert existing_only is True

        def __enter__(self) -> FakeOwnerLock:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def validate_for_root(self, *_args: object) -> None:
            return None

    resources = SimpleNamespace(
        paths=SimpleNamespace(state_root=root),
        root_device=1,
        root_inode=2,
        control=SimpleNamespace(get_head=lambda: control_head),
        tasks=SimpleNamespace(get_task=lambda _key: stored_task),
        bindings=(SimpleNamespace(project_id="project.one", role_id="role.one"),),
        workspace_managers=(object(),),
        configuration=object(),
        execution=object(),
        invocations=object(),
        artifacts=object(),
        catalog=object(),
        validate=lambda: None,
        validate_retained_provider_recovery_capsule=lambda *_args: None,
    )

    class FakeFactory:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def open_existing(self) -> Any:
            return resources

    async def reconcile_locked(
        self: ProductRunner,
        _key: TaskKey,
        _attempt_id: str,
        *,
        actor_kind: str,
        actor_id: str,
        reason: str,
        confining_rules: tuple[object, ...],
        lease: Any,
    ) -> ProductProjection:
        assert lease is not None
        assert self._process_use_generation == "7"
        assert lease.generation == "7"
        observed.append((actor_kind, actor_id, reason))
        return projection

    monkeypatch.setattr(reconciliation, "LocalOwnerLock", FakeOwnerLock)
    monkeypatch.setattr(
        reconciliation,
        "ProductProviderRuntimeConfigurationLoader",
        lambda _root: SimpleNamespace(load=lambda: SimpleNamespace(launch_digest="pinned")),
    )
    monkeypatch.setattr(reconciliation, "ProductRuntimeResourceFactory", FakeFactory)
    monkeypatch.setattr(reconciliation, "RecoveryCapsuleV2", FakeCapsule)
    monkeypatch.setattr(reconciliation, "load_recovery_capsule", lambda *_args, **_kwargs: capsule)
    monkeypatch.setattr(reconciliation, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(generations, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(
        reconciliation, "observe_process", lambda _process: SimpleNamespace(status="ABSENT")
    )
    monkeypatch.setattr(ProductRunner, "_reconcile_attempt_locked", reconcile_locked)

    result = reconciliation.reconcile_product_attempt(
        root, "runtime.one", "project.one", "task.one", "run.one", "attempt.one", "reviewed choice"
    )

    assert result == projection
    assert observed == [("USER", "operator.local", "reviewed choice")]


def _older_generation_proof(
    monkeypatch: pytest.MonkeyPatch, *, recorded_boot: str, current_boot: str | None
) -> tuple[Any, Any, list[int]]:
    """A STOPPED owner at generation 7 whose Attempt process use lives in generation 3."""
    from contextlib import asynccontextmanager

    from agent_harness.core.product_runner_types import (
        ProcessBoundaryContext,
        ProcessBoundaryRequest,
    )
    from agent_harness.runtime.local import LocalProcessObservationError
    from agent_harness.state.invocations import ProviderInvocationKey

    key = ProviderInvocationKey(
        scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
        attempt_id="attempt.one",
        request_id="request.one",
    )

    class FakeCapsule:
        profiles = (SimpleNamespace(profile_id="profile.one"),)

    class FakeIntent:
        invocation_key = key
        process_use_id = "codex.process-use." + "d" * 32
        unit_name = "harness-profile-one.scope"
        profile_id = "profile.one"

    record = SimpleNamespace(
        intent=SimpleNamespace(
            runtime_id="runtime.one",
            owner_generation=3,
            capsule_digest="a" * 64,
            intent_payload=b"fixture intent",
        ),
        events=(SimpleNamespace(event_kind="PROVEN_EMPTY", sequence=2, event_digest="c" * 64),),
    )
    recovery_generations: list[int] = []

    class FakeLock:
        def revalidate(self) -> None:
            return None

    @asynccontextmanager
    async def fake_recovery(_runtime: str, generation: int, *_args: Any, **kwargs: Any) -> Any:
        recovery_generations.append(generation)
        async with kwargs["recovery_fence"]:
            await kwargs["_locked_result_consumer"](
                SimpleNamespace(recovered_process_use_ids=(), already_proven_empty_ids=("x",)),
                FakeLock(),
            )
            yield SimpleNamespace(journal_records=(record,), profile_lock=FakeLock())

    def boot() -> str:
        if current_boot is None:
            raise LocalProcessObservationError("unavailable")
        return current_boot

    owner = SimpleNamespace(
        state="STOPPED",
        execution_basis="CODEX_PROCESS_BOUND_V1",
        provider_recovery_capsule_digest="a" * 64,
        identity=SimpleNamespace(runtime_id="runtime.one", generation=7),
        process=SimpleNamespace(boot_id="b" * 8 + "-0000-4000-8000-" + "0" * 12),
    )
    resources = SimpleNamespace(
        invocations=SimpleNamespace(
            list_process_uses=lambda _rt, generation, **_kw: SimpleNamespace(
                records=(record,) if generation == 3 else (), next_cursor=None
            ),
            get_process_use=lambda _id: record,
        ),
        control=SimpleNamespace(
            get_owner_revision=lambda generation, _revision: SimpleNamespace(
                identity=SimpleNamespace(runtime_id="runtime.one", generation=generation),
                process=SimpleNamespace(boot_id=recorded_boot),
            )
        ),
    )
    monkeypatch.setattr(reconciliation, "RecoveryCapsuleV2", FakeCapsule)
    monkeypatch.setattr(reconciliation, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(generations, "capsule_sha256", lambda _capsule: "a" * 64)
    monkeypatch.setattr(reconciliation, "TaskAttemptProcessUseIntentV2", FakeIntent)
    monkeypatch.setattr(generations, "TaskAttemptProcessUseIntentV2", FakeIntent)
    monkeypatch.setattr(reconciliation, "decode_process_use_intent_v2", lambda *_args: FakeIntent())
    monkeypatch.setattr(generations, "decode_process_use_intent_v2", lambda *_args: FakeIntent())
    monkeypatch.setattr(
        reconciliation, "load_recovery_capsule", lambda *_args, **_kwargs: FakeCapsule()
    )
    monkeypatch.setattr(reconciliation, "recover_profile_process_use_session", fake_recovery)
    monkeypatch.setattr(reconciliation, "read_current_boot_id", boot, raising=False)
    monkeypatch.setattr(
        reconciliation,
        "validate_process_use_record",
        lambda *_args, **_kwargs: None,
        raising=False,
    )
    boundary_class: Any = reconciliation._ProcessBoundProof
    boundary = boundary_class(resources, object(), owner, FakeCapsule(), "project.one")
    monkeypatch.setattr(boundary, "_validate_authority", lambda: None)
    request = ProcessBoundaryRequest(
        context=ProcessBoundaryContext("runtime.one", 7, "a" * 64),
        provider_id="provider.codex",
        profile_id="profile.one",
        invocation_key=key,
    )
    return boundary, request, recovery_generations


def test_reconcile_proof_selects_the_older_generation_that_holds_the_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    boot = "e" * 8 + "-0000-4000-8000-" + "0" * 12
    boundary, request, recovery_generations = _older_generation_proof(
        monkeypatch, recorded_boot=boot, current_boot=boot
    )

    proof = asyncio.run(boundary.resolve(request))

    assert recovery_generations == [3]
    assert proof.empty is True
    assert proof.detail.startswith("PROVEN_EMPTY:")
    asyncio.run(boundary.close_candidates())


def test_reconcile_proof_after_a_boot_change_skips_reobservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_boot = "e" * 8 + "-0000-4000-8000-" + "0" * 12
    new_boot = "f" * 8 + "-0000-4000-8000-" + "0" * 12
    boundary, request, recovery_generations = _older_generation_proof(
        monkeypatch, recorded_boot=old_boot, current_boot=new_boot
    )

    proof = asyncio.run(boundary.resolve(request))

    assert recovery_generations == []
    assert proof.empty is True
    assert proof.detail == f"BOOT_CHANGED:{old_boot}:{new_boot}"
    assert asyncio.run(boundary.consume(request, proof)) is True


def test_reconcile_proof_with_unknown_current_boot_keeps_fresh_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_boot = "e" * 8 + "-0000-4000-8000-" + "0" * 12
    boundary, request, recovery_generations = _older_generation_proof(
        monkeypatch, recorded_boot=old_boot, current_boot=None
    )

    asyncio.run(boundary.resolve(request))

    assert recovery_generations == [3]
    asyncio.run(boundary.close_candidates())
