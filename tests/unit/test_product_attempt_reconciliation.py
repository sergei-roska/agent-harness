from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_harness.contracts.execution import RunScope
from agent_harness.control_plane import operator
from agent_harness.core.product_projection import ProductProjection
from agent_harness.core.product_runner import ProductRunner
from agent_harness.runtime import product_attempt_reconciliation as reconciliation
from agent_harness.state.tasks import TaskKey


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

    result = reconciliation.reconcile_product_attempt(
        root, "runtime.one", "project.one", "task.one", "attempt.one", "User chose to park"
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
                "attempt_id": "attempt.one",
                "reason": "I have reviewed the unknown effect and choose to record it.",
            }
        ),
        encoding="utf-8",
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
    monkeypatch.setattr(
        reconciliation, "observe_process", lambda _process: SimpleNamespace(status="ABSENT")
    )
    monkeypatch.setattr(ProductRunner, "_reconcile_attempt_locked", reconcile_locked)

    result = reconciliation.reconcile_product_attempt(
        root, "runtime.one", "project.one", "task.one", "attempt.one", "reviewed choice"
    )

    assert result == projection
    assert observed == [("USER", "operator.local", "reviewed choice")]
