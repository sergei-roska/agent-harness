from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from test_product_runtime_resource_factory import (
    RUNTIME,
    _runtime_command,
    _start_product_runtime,
    _startup_root,
    _valid_root,
)

import agent_harness.runtime.product_process_controller as process_controller_module
import agent_harness.runtime.product_recovery as product_recovery
import agent_harness.runtime.product_startup as product_startup
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.local import LocalOwnerLock, ProcessObservation
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessController,
    ProductRuntimeProcessInspection,
)
from agent_harness.state.runtime_control import BeginStop, RuntimeControlWriteRequest


def _inspection_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["ABSENT", "DIFFERENT_IDENTITY"] = "ABSENT",
) -> tuple[ProductRuntimeProcessController, RuntimeCommand, ProductRuntimeProcessInspection]:
    root, first = _startup_root(tmp_path, command_id="command.p3a.first")
    generation = _start_product_runtime(root, RUNTIME, first.command_id)
    owner = generation.resources.control.get_head().owner
    assert owner is not None
    generation._owner_lock.close()

    stop = _runtime_command("command.p3a.old-stop", "STOP", 1)
    service = ProductRuntimeCommandService(root, RUNTIME)
    service.register(stop)
    head = generation.resources.control.get_head()
    generation.resources.control.apply(
        RuntimeControlWriteRequest(
            write_id="write.p3a.begin-stop",
            runtime_id=RUNTIME,
            expected_revision=head.revision,
            operation=BeginStop(command_id=stop.command_id, owner_identity=owner.identity),
        )
    )
    start = _runtime_command("command.p3a.retry", "START", 1)
    service.register(start)

    controller = ProductRuntimeProcessController(root, RUNTIME)
    if process_status == "ABSENT":
        process = ProcessObservation(
            requested_identity=owner.process,
            observed_at=datetime.now(UTC),
            status="ABSENT",
        )
    else:
        process = ProcessObservation(
            requested_identity=owner.process,
            observed_at=datetime.now(UTC),
            status="DIFFERENT_IDENTITY",
            observed_identity=owner.process.model_copy(
                update={"start_time_ticks": owner.process.start_time_ticks + 1}
            ),
            process_state="S",
        )
    monkeypatch.setattr(controller, "_observe_owner", lambda _head: process)
    monkeypatch.setattr(controller, "_observe_lock", lambda: "AVAILABLE")
    inspection = controller.inspect(start.command_id)
    assert inspection.head is not None
    assert inspection.head.owner is not None and inspection.head.owner.state == "STOPPING"
    assert inspection.head.start_command is None
    assert inspection.head.stop_command is not None
    assert inspection.command is not None and inspection.command.outcome == "PENDING"
    return controller, start, inspection


def test_controller_allows_exact_abandoned_owner_with_old_stop_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, start, inspection = _inspection_fixture(
        tmp_path, monkeypatch, process_status="DIFFERENT_IDENTITY"
    )
    assert inspection.command is not None
    assert controller._can_launch(inspection.command.command, inspection.command, inspection)


def test_controller_allows_recovery_required_owner_with_old_start_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, first = _startup_root(tmp_path, command_id="command.p3a.interrupted-start")

    def fail_ready(*_args: object) -> None:
        raise RuntimeError("simulated child crash after CLAIM_START")

    monkeypatch.setattr(product_startup, "_apply_ready", fail_ready)
    with pytest.raises(product_startup.ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, first.command_id)

    control = ProductRuntimeCommandService(root, RUNTIME)
    head = control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert head.start_command is not None
    assert head.start_command.command.command_id == first.command_id

    start = _runtime_command("command.p3a.after-interrupted-start", "START", 1)
    control.register(start)
    controller = ProductRuntimeProcessController(root, RUNTIME)
    monkeypatch.setattr(
        controller,
        "_observe_owner",
        lambda _head: ProcessObservation(
            requested_identity=head.owner.process,
            observed_at=datetime.now(UTC),
            status="ABSENT",
        ),
    )
    monkeypatch.setattr(controller, "_observe_lock", lambda: "AVAILABLE")
    inspection = controller.inspect(start.command_id)
    assert inspection.command is not None
    assert inspection.head is not None and inspection.head.recovery_only is False
    assert controller._can_launch(inspection.command.command, inspection.command, inspection)


def test_controller_allows_completed_recovery_only_failed_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, first = _startup_root(tmp_path, command_id="command.p3a.completed-first")
    generation = _start_product_runtime(root, RUNTIME, first.command_id)
    prior_owner = generation.resources.control.get_head().owner
    assert prior_owner is not None
    generation._owner_lock.close()

    retry = _runtime_command("command.p3a.completed-retry", "START", 1)
    service = ProductRuntimeCommandService(root, RUNTIME)
    service.register(retry)
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda _identity: type("Observation", (), {"status": "ABSENT"})(),
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: prior_owner.process.model_copy(update={"pid": prior_owner.process.pid + 1}),
    )

    apply_claim = product_startup._apply_claim
    failed_once = False

    def interrupt_first_claim(*args: Any) -> None:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise RuntimeError("simulated failure after recovery completion")
        apply_claim(*args)

    monkeypatch.setattr(product_startup, "_apply_claim", interrupt_first_claim)
    with pytest.raises(product_startup.ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, retry.command_id)

    head = service.get_head()
    assert head.recovery_only is True
    assert head.owner is not None and head.owner.state == "FAILED"
    pending = service.get_command(retry.command_id)
    assert pending is not None and pending.outcome == "PENDING"

    controller = ProductRuntimeProcessController(root, RUNTIME)
    monkeypatch.setattr(
        controller,
        "_observe_owner",
        lambda _head: ProcessObservation(
            requested_identity=head.owner.process,
            observed_at=datetime.now(UTC),
            status="ABSENT",
        ),
    )
    monkeypatch.setattr(controller, "_observe_lock", lambda: "AVAILABLE")
    inspection = controller.inspect(retry.command_id)
    assert inspection.command is not None and inspection.command.outcome == "PENDING"
    assert inspection.head is not None and inspection.head.recovery_only is True
    assert inspection.head.owner is not None and inspection.head.owner.state == "FAILED"
    assert controller._can_launch(inspection.command.command, inspection.command, inspection)


@pytest.mark.parametrize(
    ("process_status", "lock_status"),
    (
        ("MATCH", "AVAILABLE"),
        ("UNKNOWN", "AVAILABLE"),
        ("ABSENT", "CONTENDED"),
        ("ABSENT", "UNKNOWN"),
    ),
)
def test_controller_refuses_uncertain_owner_or_lock_observation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["MATCH", "UNKNOWN", "ABSENT"],
    lock_status: Literal["AVAILABLE", "CONTENDED", "UNKNOWN"],
) -> None:
    controller, start, inspection = _inspection_fixture(tmp_path, monkeypatch)
    assert inspection.head is not None and inspection.head.owner is not None
    identity = inspection.head.owner.process
    if process_status == "MATCH":
        process = ProcessObservation(
            requested_identity=identity,
            observed_at=datetime.now(UTC),
            status="MATCH",
            observed_identity=identity,
            process_state="S",
        )
    elif process_status == "UNKNOWN":
        process = ProcessObservation(
            requested_identity=identity,
            observed_at=datetime.now(UTC),
            status="UNKNOWN",
            diagnostic="test observation unavailable",
        )
    else:
        process = ProcessObservation(
            requested_identity=identity,
            observed_at=datetime.now(UTC),
            status="ABSENT",
        )
    monkeypatch.setattr(controller, "_observe_owner", lambda _head: process)
    monkeypatch.setattr(controller, "_observe_lock", lambda: lock_status)
    monkeypatch.setattr(process_controller_module, "_COMMAND_SECONDS", 0.2)
    launched: list[bool] = []

    def reject_unexpected_launch(*_args: object) -> object:
        launched.append(True)
        raise AssertionError("controller launched under an uncertain observation")

    monkeypatch.setattr(controller, "_launch", reject_unexpected_launch)
    result = controller.start(start)
    assert not launched
    assert result.wait_status == "TIMED_OUT"
    assert not result.spawned_candidate


def test_controller_does_not_launch_when_pending_start_is_expired(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    owner_lock = LocalOwnerLock(root).acquire()
    owner_lock.close()
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id="command.p3a.expired",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now - timedelta(seconds=2),
        deadline=now - timedelta(seconds=1),
    )
    controller = ProductRuntimeProcessController(root, RUNTIME)
    result = controller.start(command)
    assert result.command is not None
    assert result.command.outcome == "REJECTED"
    assert not result.spawned_candidate
    assert controller._candidates == []


def test_installed_wheel_controller_recovers_killed_fixed_fake_child(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    root = _valid_root(tmp_path)
    wheel_dir = tmp_path / "wheel"
    wheel_dir.mkdir()
    venv_dir = tmp_path / "external-venv"
    requirements = tmp_path / "requirements.txt"
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)

    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=checkout,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--format",
            "requirements.txt",
            "--output-file",
            str(requirements),
        ],
        cwd=checkout,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["uv", "venv", "--python", "3.13.12", str(venv_dir)],
        cwd=tmp_path,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    external_python = venv_dir / "bin" / "python"
    subprocess.run(
        ["uv", "pip", "sync", "--python", str(external_python), str(requirements)],
        cwd=tmp_path,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    wheel = next(wheel_dir.glob("agent_harness-*.whl"))
    subprocess.run(
        ["uv", "pip", "install", "--python", str(external_python), "--no-deps", str(wheel)],
        cwd=tmp_path,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    script = r"""
import asyncio
import atexit
import json
import sys
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from pathlib import Path

import agent_harness
from agent_harness.contracts import GlobalInstructionBundle, RunScope
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

root = Path(sys.argv[1])
runtime_id = "runtime.local"
package_path = Path(agent_harness.__file__).resolve()
distribution_path = Path(distribution("agent-harness").locate_file("agent_harness")).resolve()
external_root = Path(sys.prefix).resolve()
checkout = Path(sys.argv[2]).resolve()
assert sys.version_info[:3] == (3, 13, 12)
assert external_root in package_path.parents
assert external_root in distribution_path.parents
assert checkout not in package_path.parents

lease = LocalOwnerLock(root).acquire()
lease.close()
resources = ProductRuntimeResourceFactory(root, runtime_id).open_existing()
build_product_snapshot(
    resources.catalog,
    resources.configuration,
    project_id="project.alpha",
    agent_ids=("agent.fake",),
    global_instructions=GlobalInstructionBundle(
        bundle_id="instructions.p3a", revision=1, text="Offline recovery smoke."
    ),
    snapshot_id="snapshot.p3a",
    created_at=datetime.now(UTC),
)
runner = resources.bindings[0].runner
key = asyncio.run(
    runner.submit(
        task_id="task.p3a",
        goal="Keep this disposable task record across owner recovery.",
        acceptance_criteria=("The durable task and run remain readable.",),
        snapshot_id="snapshot.p3a",
    )
)
scope = RunScope(project_id=key.project_id, task_id=key.task_id, run_id="run.1")
before_task = resources.tasks.get_task(key)
before_run = resources.execution.get_run_bundle(scope)
before_workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert before_task is not None and before_run is not None
assert before_task.task.task_id == key.task_id
assert before_run.bundle.run.scope == scope
assert before_run.bundle.attempts == ()

controller = ProductRuntimeProcessController(root, runtime_id)
def cleanup():
    try:
        inspection = controller.inspect()
        head = inspection.head
        if head is not None and head.owner is not None and head.owner.state == "RUNNING":
            stop = RuntimeCommand(
                command_id="command.p3a.cleanup",
                runtime_id=runtime_id,
                actor_ref="user.owner",
                operation="STOP",
                target_generation=head.last_generation,
                requested_at=datetime.now(UTC),
                deadline=datetime.now(UTC) + timedelta(seconds=20),
            )
            controller.stop(stop)
    except Exception:
        pass
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.kill()
            candidate.process.wait(timeout=5)
atexit.register(cleanup)
launches = []
launch = controller._launch
def track_launch(command, binding, command_end):
    child = launch(command, binding, command_end)
    launches.append((command.command_id, child))
    return child
controller._launch = track_launch
first = RuntimeCommand(
    command_id="command.p3a.first",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=0,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(hours=1),
)
async def start_and_kill_first_child():
    with runner._lock(key):
        started = await asyncio.to_thread(controller.start, first)
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        assert started.command.command.command_id == first.command_id
        assert started.command.command.execution_basis == "FIXED_FAKE_V1"
        assert started.command.runtime_state == "RUNNING"
        assert started.spawned_candidate is True
        assert started.inspection.head is not None and started.inspection.head.owner is not None
        assert started.inspection.head.owner.identity.generation == 1
        old_owner = started.inspection.head.owner
        child = next(
            process
            for command_id, process in launches
            if command_id == first.command_id and process.pid == old_owner.process.pid
        )
        child.kill()
        child.wait(timeout=5)
        return started, old_owner

started, old_owner = asyncio.run(start_and_kill_first_child())

after_kill = controller.inspect(first.command_id)
assert after_kill.process is not None and after_kill.process.status == "ABSENT"
assert after_kill.lock_status == "AVAILABLE"
second = RuntimeCommand(
    command_id="command.p3a.recovery",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(hours=1),
)
recovered = asyncio.run(asyncio.to_thread(controller.start, second))
assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
assert recovered.command.command.command_id == second.command_id
assert recovered.command.command.execution_basis == "FIXED_FAKE_V1"
assert recovered.command.runtime_state == "RUNNING"
assert recovered.inspection.head is not None and recovered.inspection.head.owner is not None
assert recovered.inspection.head.owner.identity.generation == 2
first_record = resources.control.get_command(first.command_id)
second_record = resources.control.get_command(second.command_id)
assert first_record is not None and first_record.outcome == "SUCCEEDED"
assert first_record.acknowledged_by == old_owner.identity
assert second_record is not None and second_record.outcome == "SUCCEEDED"
assert second_record.acknowledged_by == recovered.inspection.head.owner.identity

history = []
for revision in range(1, 16):
    record = resources.control.get_owner_revision(1, revision)
    if record is None:
        break
    history.append(record.state)
assert "RECOVERY_REQUIRED" in history and "FAILED" in history

task = resources.tasks.get_task(key)
run = resources.execution.get_run_bundle(scope)
workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert task is not None and task.task.task_id == key.task_id
assert run is not None and run.bundle.run.scope == scope
assert task.task.snapshot_id == before_task.task.snapshot_id
assert task.task.goal == before_task.task.goal
assert task.task.state == before_task.task.state
assert run.bundle.snapshot.snapshot_id == before_run.bundle.snapshot.snapshot_id
assert run.bundle.run.scope == before_run.bundle.run.scope
assert run.bundle.run.state == before_run.bundle.run.state
assert workspace.workspace_path == before_workspace.workspace_path
assert workspace.git_dir_identity == before_workspace.git_dir_identity
attempt_ids = [attempt.attempt_id for attempt in run.bundle.attempts]
invocations = [
    resources.invocations.get_invocation_for_attempt(scope, attempt_id)
    for attempt_id in attempt_ids
]
assert len(invocations) == len(attempt_ids)
for record in invocations:
    assert record is not None
print(json.dumps({
    "package_path": str(package_path),
    "first_generation": old_owner.identity.generation,
    "recovered_generation": recovered.inspection.head.owner.identity.generation,
    "owner_history": history,
    "generation_1_start_outcome": first_record.outcome,
    "generation_1_start_owner": first_record.acknowledged_by.generation,
    "task_state_before": before_task.task.state,
    "task_state_after": task.task.state,
    "run_state_before": before_run.bundle.run.state,
    "run_state_after": run.bundle.run.state,
    "task_id_stable": task.task.task_id == before_task.task.task_id,
    "run_id_stable": run.bundle.run.scope.run_id == before_run.bundle.run.scope.run_id,
    "steps_after": len(run.bundle.steps),
    "attempts_after": len(attempt_ids),
    "invocations_after": len([item for item in invocations if item is not None]),
    "workspace_path": str(workspace.workspace_path),
    "workspace_exists": workspace.workspace_path.is_dir(),
}))
stop = RuntimeCommand(
    command_id="command.p3a.stop",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="STOP",
    target_generation=2,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(hours=1),
)
stopped = asyncio.run(asyncio.to_thread(controller.stop, stop))
assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
"""
    smoke = subprocess.run(
        [str(external_python), "-I", "-c", script, str(root), str(checkout)],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert smoke.returncode == 0, f"installed smoke failed:\n{smoke.stdout}\n{smoke.stderr}"
    report = json.loads(smoke.stdout)
    assert report["first_generation"] == 1
    assert report["recovered_generation"] == 2
    assert "RECOVERY_REQUIRED" in report["owner_history"]
    assert "FAILED" in report["owner_history"]
    assert report["task_id_stable"] is True
    assert report["run_id_stable"] is True
    assert report["workspace_exists"] is True
    assert report["steps_after"] == 0
    assert report["attempts_after"] == 0
    assert report["invocations_after"] == 0
    assert report["attempts_after"] == report["invocations_after"]
    print(json.dumps(report, sort_keys=True))
