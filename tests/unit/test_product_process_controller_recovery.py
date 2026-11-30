from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast

import pytest
from codex_credential_support import seed_eligible
from scope_support import (
    MANAGER_CONTEXT_AVAILABLE,
    PIDFD_OPEN_AVAILABLE,
    USER_MANAGER_AVAILABLE,
    stop_units,
)
from test_product_runtime_resource_factory import (
    RUNTIME,
    _configure_codex_capsule,
    _runtime_command,
    _start_product_runtime,
    _startup_root,
    _valid_root,
)

import agent_harness
import agent_harness.runtime.product_offline_composition as offline_composition
import agent_harness.runtime.product_process_controller as process_controller_module
import agent_harness.runtime.product_recovery as product_recovery
import agent_harness.runtime.product_startup as product_startup
from agent_harness.contracts.runtime import RuntimeCommand, RuntimeCommandRecord
from agent_harness.runtime.local import (
    LocalOwnerLock,
    ProcessObservation,
    read_current_process_identity,
)
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_offline_composition import (
    ProductOfflineComposition,
    prepare_fake_app_server,
)
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessController,
    ProductRuntimeProcessInspection,
)
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory
from agent_harness.runtime.product_startup import (
    ProductRuntimeStartupError,
    start_product_runtime,
)
from agent_harness.runtime.product_systemd_fake_composition import (
    ProductSystemdFakeComposition,
)
from agent_harness.state.runtime_control import (
    BeginStop,
    RuntimeControlWriteRequest,
)


def _inspection_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["ABSENT", "DIFFERENT_IDENTITY"] = "ABSENT",
) -> tuple[
    Path,
    ProductRuntimeProcessController,
    RuntimeCommand,
    ProductRuntimeProcessInspection,
]:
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
    return root, controller, start, inspection


def test_controller_allows_exact_abandoned_owner_with_old_stop_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _root, controller, start, inspection = _inspection_fixture(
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


def _recovery_only_partial_inspection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[
    Path,
    ProductRuntimeProcessController,
    RuntimeCommand,
    ProductRuntimeProcessInspection,
]:
    root, controller, start, _inspection = _inspection_fixture(tmp_path, monkeypatch)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "STOPPING"
    assert head.owner.resource_digest is not None
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda _identity: type("Observation", (), {"status": "ABSENT"})(),
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: head.owner.process.model_copy(update={"pid": head.owner.process.pid + 1}),
    )

    async def fail_scan(*_args: object) -> product_recovery.ProductRecoveryAssessment:
        return product_recovery.ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="injected partial recovery fence"
        )

    monkeypatch.setattr(product_recovery, "_scan_projects", fail_scan)
    owner_lock = LocalOwnerLock(root, existing_only=True).acquire()
    try:
        recovery = product_recovery.recover_abandoned_product_generation(
            resources,
            owner_lock,
            expected_resource_digest=head.owner.resource_digest,
        )
    finally:
        owner_lock.close()
    assert recovery.status == "GLOBAL_UNSAFE"
    inspection = controller.inspect(start.command_id)
    assert inspection.head is not None and inspection.head.recovery_only is True
    assert inspection.head.owner is not None and inspection.head.owner.state == "RECOVERY_REQUIRED"
    assert inspection.head.stop_command is not None
    assert inspection.command is not None and inspection.command.outcome == "PENDING"
    return root, controller, start, inspection


def test_controller_allows_recovery_only_partial_proof_retry_with_old_stop_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, controller, _start, inspection = _recovery_only_partial_inspection(tmp_path, monkeypatch)
    assert inspection.command is not None
    assert controller._can_launch(inspection.command.command, inspection.command, inspection)
    prior_start = ProductRuntimeCommandService(root, RUNTIME).get_command("command.p3a.first")
    assert prior_start is not None and prior_start.outcome == "SUCCEEDED"
    assert inspection.head is not None
    with_prior_start = inspection.model_copy(
        update={"head": inspection.head.model_copy(update={"start_command": prior_start})}
    )
    assert with_prior_start.command is not None
    assert controller._can_launch(
        with_prior_start.command.command, with_prior_start.command, with_prior_start
    )


@pytest.mark.parametrize(
    ("process_status", "lock_status"),
    (
        ("MATCH", "AVAILABLE"),
        ("UNKNOWN", "AVAILABLE"),
        ("ABSENT", "CONTENDED"),
        ("ABSENT", "UNKNOWN"),
    ),
)
def test_controller_refuses_recovery_only_partial_retry_without_exact_observations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["MATCH", "UNKNOWN", "ABSENT"],
    lock_status: Literal["AVAILABLE", "CONTENDED", "UNKNOWN"],
) -> None:
    _root, controller, start, inspection = _recovery_only_partial_inspection(tmp_path, monkeypatch)
    assert inspection.head is not None and inspection.head.owner is not None
    owner_process = inspection.head.owner.process
    if process_status == "MATCH":
        process = ProcessObservation(
            requested_identity=owner_process,
            observed_at=datetime.now(UTC),
            status="MATCH",
            observed_identity=owner_process,
            process_state="S",
        )
    elif process_status == "UNKNOWN":
        process = ProcessObservation(
            requested_identity=owner_process,
            observed_at=datetime.now(UTC),
            status="UNKNOWN",
            diagnostic="test observation unavailable",
        )
    else:
        process = ProcessObservation(
            requested_identity=owner_process,
            observed_at=datetime.now(UTC),
            status="ABSENT",
        )
    monkeypatch.setattr(controller, "_observe_owner", lambda _head: process)
    monkeypatch.setattr(controller, "_observe_lock", lambda: lock_status)
    inspection = controller.inspect(start.command_id)
    assert inspection.command is not None
    assert not controller._can_launch(inspection.command.command, inspection.command, inspection)


@pytest.mark.parametrize("reference_kind", ("START", "STOP"))
def test_controller_refuses_recovery_only_partial_retry_with_mismatched_history_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reference_kind: Literal["START", "STOP"],
) -> None:
    _root, controller, start, inspection = _recovery_only_partial_inspection(tmp_path, monkeypatch)
    assert inspection.head is not None and inspection.head.owner is not None
    now = datetime.now(UTC)
    operation = reference_kind
    target_generation = 2
    bad_command = RuntimeCommand(
        command_id=f"command.p3b.bad-{reference_kind.lower()}",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation=operation,
        target_generation=target_generation,
        requested_at=now - timedelta(seconds=2),
        deadline=now + timedelta(seconds=20),
        execution_basis="FIXED_FAKE_V1" if operation == "START" else None,
    )
    bad_record = RuntimeCommandRecord(
        command=bad_command,
        outcome="REJECTED",
        acknowledged_at=now,
        reason="injected mismatched history reference",
    )
    bad_head = inspection.head.model_copy(
        update={"start_command" if operation == "START" else "stop_command": bad_record}
    )
    bad_inspection = inspection.model_copy(update={"head": bad_head})
    assert bad_inspection.command is not None
    assert not controller._can_launch(
        bad_inspection.command.command, bad_inspection.command, bad_inspection
    )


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
    _root, controller, start, inspection = _inspection_fixture(tmp_path, monkeypatch)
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


def test_installed_wheel_private_process_bound_child_starts_and_drains_stop(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    root = _valid_root(tmp_path)
    owner_lock = LocalOwnerLock(root).acquire()
    owner_lock.close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex)
    _configure_codex_capsule(
        root,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    start_command = _runtime_command("command.offline.child.first", "START", 0, seconds=60)
    try:
        first = controller.start(start_command)
        assert first.spawned_candidate
        start_deadline = time.monotonic() + 45
        while first.wait_status == "TIMED_OUT" and time.monotonic() < start_deadline:
            assert first.command is not None
            assert first.command.outcome in ("PENDING", "SUCCEEDED")
            first = controller.start(start_command)
            assert not first.spawned_candidate
        assert first.wait_status == "RESOLVED"
        assert first.command is not None and first.command.outcome == "SUCCEEDED"
        first_owner = first.inspection.head.owner if first.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_V1"
        assert Path(f"/proc/{first_owner.process.pid}/environ").read_bytes() == b""
        stopped = controller.stop(_runtime_command("command.offline.child.stop", "STOP", 1))
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.command.runtime_state == "STOPPED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.kill()
                candidate.process.wait(timeout=10)


# This covers process-bound parent crashes before START registration and before spawn only, not
# process-scope containment or the full P3 matrix.
@pytest.mark.parametrize("crash_point", ("before_spawn", "before_intent"))
def test_installed_wheel_process_bound_before_spawn_crash_retries_exact_start(
    tmp_path: Path,
    crash_point: Literal["before_spawn", "before_intent"],
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    root = _valid_root(tmp_path)
    LocalOwnerLock(root).acquire().close()
    command = _runtime_command(f"command.p3j.{crash_point}", "START", 0, seconds=120)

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
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(external_python, support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_script = """
import sys
from pathlib import Path
from agent_harness.runtime.product_offline_composition import prepare_fake_app_server
prepare_fake_app_server(Path(sys.argv[1]))
"""
    subprocess.run(
        [str(external_python), "-I", "-c", prepare_script, str(fake_codex)],
        cwd=tmp_path,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )
    process_use_root = profiles_root / "profile.codex" / ".offline-process-use"
    assert not process_use_root.exists()
    store_paths = tuple(
        root / name for name in ("tasks.sqlite", "execution.sqlite", "invocations.sqlite")
    )
    store_digests = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in store_paths
    }

    crash_script = r"""
import os
import sys
from pathlib import Path

import agent_harness
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
command = RuntimeCommand.model_validate_json(sys.argv[3])
provider_digest = sys.argv[4]
crash_point = sys.argv[5]
assert checkout not in Path(agent_harness.__file__).resolve().parents
assert Path(sys.prefix).resolve() in Path(agent_harness.__file__).resolve().parents
service = ProductRuntimeCommandService(root, command.runtime_id)
controller = ProductRuntimeProcessController(
    root, command.runtime_id, _offline_composition=ProductOfflineComposition()
)

def exit_before_intent(_command, _registration_end):
    assert service.get_command(command.command_id) is None
    inspection = controller.inspect(command.command_id)
    assert inspection.command is None
    assert inspection.head is not None and inspection.head.last_generation == 0
    assert inspection.head.owner is None
    assert inspection.head.start_command is None and inspection.head.stop_command is None
    assert inspection.process is None
    assert inspection.lock_status == "AVAILABLE"
    os.write(1, b"PROCESS_BOUND_BEFORE_INTENT\n")
    os._exit(84)

def exit_before_spawn(start_command, binding, _command_end):
    assert start_command.command_id == command.command_id
    assert start_command.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert binding.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert binding.provider_runtime_digest == provider_digest
    record = service.get_command(command.command_id)
    assert record is not None and record.outcome == "PENDING"
    assert record.command.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert record.command.model_dump(exclude={"execution_basis"}) == command.model_dump(
        exclude={"execution_basis"}
    )
    inspection = controller.inspect(command.command_id)
    assert inspection.status == "KNOWN"
    assert inspection.command is not None and inspection.command.outcome == "PENDING"
    assert inspection.head is not None and inspection.head.last_generation == 0
    assert inspection.head.owner is None
    assert inspection.head.start_command is None
    assert inspection.process is None
    assert inspection.lock_status == "AVAILABLE"
    os.write(1, b"PROCESS_BOUND_PRE_SPAWN\n")
    os._exit(87)

if crash_point == "before_intent":
    controller._register = exit_before_intent
else:
    controller._launch = exit_before_spawn
controller.start(command)
raise SystemExit("injected parent failure did not exit at the selected crash point")
"""
    crash = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            crash_script,
            str(root),
            str(checkout),
            command.model_dump_json(),
            provider_digest,
            crash_point,
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if crash_point == "before_intent":
        assert crash.returncode == 84, (crash.stdout, crash.stderr)
        assert crash.stdout == "PROCESS_BOUND_BEFORE_INTENT\n"
    else:
        assert crash.returncode == 87, (crash.stdout, crash.stderr)
        assert crash.stdout == "PROCESS_BOUND_PRE_SPAWN\n"

    service = ProductRuntimeCommandService(root, RUNTIME)
    pending = service.get_command(command.command_id)
    if crash_point == "before_intent":
        # The crash precedes the durable START registration: no command, binding or capsule.
        assert pending is None
        head_after_crash = service.get_head()
        assert head_after_crash.start_command is None and head_after_crash.stop_command is None
    else:
        assert pending is not None and pending.outcome == "PENDING"
        assert pending.command.execution_basis == "CODEX_PROCESS_BOUND_V1"
        assert pending.command.model_dump(exclude={"execution_basis"}) == command.model_dump(
            exclude={"execution_basis"}
        )
    assert service.get_head().last_generation == 0
    assert service.get_head().owner is None
    inspection = ProductRuntimeProcessController(
        root, RUNTIME, _offline_composition=ProductOfflineComposition()
    ).inspect(command.command_id)
    assert inspection.head is not None and inspection.head.last_generation == 0
    assert inspection.head.owner is None
    assert inspection.process is None
    assert inspection.lock_status == "AVAILABLE"
    assert not process_use_root.exists()
    if crash_point == "before_spawn":
        binding_after_crash = service.pin_launch_binding(start_command_id=command.command_id)
        assert binding_after_crash.execution_basis == "CODEX_PROCESS_BOUND_V1"
        assert binding_after_crash.provider_runtime_digest == provider_digest
    assert {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in store_paths
    } == store_digests

    retry_script = r"""
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import agent_harness
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
command = RuntimeCommand.model_validate_json(sys.argv[3])
provider_digest = sys.argv[4]
crash_point = sys.argv[5]
assert checkout not in Path(agent_harness.__file__).resolve().parents
assert Path(sys.prefix).resolve() in Path(agent_harness.__file__).resolve().parents
composition = ProductOfflineComposition()
controller = ProductRuntimeProcessController(
    root, command.runtime_id, _offline_composition=composition
)
service = ProductRuntimeCommandService(root, command.runtime_id)
pending = service.get_command(command.command_id)
if crash_point == "before_intent":
    assert pending is None
else:
    assert pending is not None and pending.outcome == "PENDING"
    assert pending.command.execution_basis == "CODEX_PROCESS_BOUND_V1"
    binding = service.pin_launch_binding(start_command_id=command.command_id)
    assert binding.provider_runtime_digest == provider_digest
launch_calls = []
original_launch = controller._launch
def count_launches(start_command, launch_binding, command_end):
    launch_calls.append(start_command.command_id)
    if len(launch_calls) > 1:
        raise AssertionError("identical START attempted a second candidate launch")
    return original_launch(start_command, launch_binding, command_end)
controller._launch = count_launches
started = controller.start(command)
try:
    assert started.spawned_candidate
    assert launch_calls == [command.command_id]
    candidate_count = len(controller._candidates)
    candidate_pids = tuple(candidate.process.pid for candidate in controller._candidates)
    assert candidate_pids
    assert all(candidate.process.poll() is None for candidate in controller._candidates)
    recovery_deadline = time.monotonic() + max(
        0.0, (command.deadline - datetime.now(UTC)).total_seconds()
    )
    while (
        started.command is not None
        and started.command.outcome == "PENDING"
        and time.monotonic() < recovery_deadline
    ):
        started = controller.start(command)
        assert len(controller._candidates) == candidate_count
        assert (
            tuple(candidate.process.pid for candidate in controller._candidates)
            == candidate_pids
        )
        assert all(candidate.process.poll() is None for candidate in controller._candidates)
        assert launch_calls == [command.command_id]
    assert started.command is not None and started.command.outcome == "SUCCEEDED", {
        "wait_status": started.wait_status,
        "command": started.command,
        "head": started.inspection.head,
        "process": started.inspection.process,
        "lock_status": started.inspection.lock_status,
    }
    assert launch_calls == [command.command_id]
    assert started.command.command.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert started.command.command.model_dump(exclude={"execution_basis"}) == command.model_dump(
        exclude={"execution_basis"}
    )
    assert started.inspection.head is not None and started.inspection.head.owner is not None
    owner = started.inspection.head.owner
    assert started.inspection.head.last_generation == 1
    assert owner.identity.generation == 1 and owner.state == "RUNNING"
    assert owner.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert owner.provider_recovery_capsule_digest is not None
    resources = ProductRuntimeResourceFactory(
        root,
        command.runtime_id,
        expected_provider_runtime_digest=provider_digest,
    ).open_existing()
    resources.validate_provider_recovery_capsule(1, owner.provider_recovery_capsule_digest)
    stop = RuntimeCommand(
        command_id=f"command.p3j.{crash_point}-stop",
        runtime_id=command.runtime_id,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(seconds=20),
    )
    stopped = controller.stop(stop)
    assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
    assert stopped.command.runtime_state == "STOPPED"
    assert stopped.child_exit_code == 0
    assert stopped.inspection.lock_status == "AVAILABLE"
    print(json.dumps({"generation": 1, "basis": owner.execution_basis, "stopped": True}))
finally:
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.kill()
        candidate.process.wait(timeout=5)
"""
    retry = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            retry_script,
            str(root),
            str(checkout),
            command.model_dump_json(),
            provider_digest,
            crash_point,
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert retry.returncode == 0, (retry.stdout, retry.stderr)
    assert json.loads(retry.stdout) == {
        "generation": 1,
        "basis": "CODEX_PROCESS_BOUND_V1",
        "stopped": True,
    }


def test_systemd_test_start_persists_distinct_basis_and_refuses_fake_mode_before_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex)
    _configure_codex_capsule(
        root,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )
    systemd_composition = ProductSystemdFakeComposition()
    service = ProductRuntimeCommandService(root, RUNTIME)
    command = _runtime_command("command.systemd-test.start", "START", 0)
    service.register_systemd_test_start(command, composition=systemd_composition)
    binding = service.pin_launch_binding(start_command_id=command.command_id)
    assert binding.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
    stored = service.get_command(command.command_id)
    assert stored is not None
    assert stored.command.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"

    host_calls: list[str] = []

    def unexpected_process_query(*_args: object) -> Any:
        host_calls.append("process")
        pytest.fail("unexpected process query")

    def unexpected_task_scan(*_args: object) -> Any:
        host_calls.append("task-scan")
        pytest.fail("unexpected Task scan")

    monkeypatch.setattr(product_recovery, "observe_process", unexpected_process_query)
    monkeypatch.setattr(product_recovery, "_scan_projects", unexpected_task_scan)
    with pytest.raises(ProductRuntimeStartupError):
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=binding,
            _offline_composition=ProductOfflineComposition(),
        )
    assert host_calls == []
    head = service.get_head()
    assert head.owner is None
    assert head.last_generation == 0
    pending = service.get_command(command.command_id)
    assert pending is not None and pending.outcome == "PENDING"


def test_systemd_test_owner_refuses_cross_mode_recovery_before_host_or_task_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = SimpleNamespace(
        identity=SimpleNamespace(generation=1),
        execution_basis="CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        resource_digest="resource-digest",
        provider_recovery_capsule_digest="capsule-digest",
    )
    head = SimpleNamespace(owner=owner, recovery_only=False)
    resources = SimpleNamespace(
        paths=SimpleNamespace(state_root=tmp_path),
        root_device=1,
        root_inode=2,
        validate=lambda: None,
        control=SimpleNamespace(get_head=lambda: head),
        validate_retained_provider_recovery_capsule=lambda *_args: None,
    )
    owner_lock = SimpleNamespace(validate_for_root=lambda *_args: None)
    host_calls: list[str] = []

    def unexpected_process_query(*_args: object) -> Any:
        host_calls.append("process")
        pytest.fail("cross-mode recovery queried the owner process")

    def unexpected_task_scan(*_args: object) -> Any:
        host_calls.append("task-scan")
        pytest.fail("cross-mode recovery scanned Tasks")

    monkeypatch.setattr(product_recovery, "observe_process", unexpected_process_query)
    monkeypatch.setattr(product_recovery, "_scan_projects", unexpected_task_scan)
    result = product_recovery.recover_abandoned_product_generation(
        cast(Any, resources),
        cast(Any, owner_lock),
        expected_resource_digest="resource-digest",
        offline_composition=ProductOfflineComposition(),
    )
    assert result.status == "GLOBAL_UNSAFE"
    assert result.detail == "owner execution basis and composition differ"
    assert host_calls == []


@pytest.mark.skipif(
    not USER_MANAGER_AVAILABLE or not PIDFD_OPEN_AVAILABLE or not MANAGER_CONTEXT_AVAILABLE,
    reason="requires a real user systemd manager and pidfd support",
)
@pytest.mark.parametrize(
    "cancel_active_turn", (False, True), ids=("normal-completion", "active-turn-cancellation")
)
def test_installed_wheel_systemd_fake_owner_observes_scope_and_drains_stop(
    tmp_path: Path, cancel_active_turn: bool
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed wheel")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    systemd_run_binary = shutil.which("systemd-run")
    systemctl_binary = shutil.which("systemctl")
    busctl_binary = shutil.which("busctl")
    env_binary = shutil.which("env")
    if (
        systemd_run_binary is None
        or systemctl_binary is None
        or busctl_binary is None
        or env_binary is None
    ):
        pytest.skip("installed-wheel systemd test requires the local systemd tools")
    systemd_run_binary = str(Path(systemd_run_binary).resolve(strict=True))
    systemctl_binary = str(Path(systemctl_binary).resolve(strict=True))
    busctl_binary = str(Path(busctl_binary).resolve(strict=True))
    env_binary = str(Path(env_binary).resolve(strict=True))
    copied_systemd_tools = tmp_path / "systemd-tools"
    copied_systemd_tools.mkdir(mode=0o700)
    copied_binaries: dict[str, str] = {}
    for name, source in (
        ("systemd-run", systemd_run_binary),
        ("systemctl", systemctl_binary),
        ("busctl", busctl_binary),
        ("env", env_binary),
    ):
        destination = copied_systemd_tools / name
        shutil.copyfile(source, destination)
        destination.chmod(Path(source).stat().st_mode & 0o777)
        copied_binaries[name] = str(destination)
    systemd_run_binary = copied_binaries["systemd-run"]
    systemctl_binary = copied_binaries["systemctl"]
    busctl_binary = copied_binaries["busctl"]
    env_binary = copied_binaries["env"]
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex, wait_for_cancel=cancel_active_turn)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
        systemd_run_binary=systemd_run_binary,
        systemctl_binary=systemctl_binary,
        busctl_binary=busctl_binary,
        env_binary=env_binary,
        runtime_directory=f"/run/user/{os.getuid()}",
        cgroup_root_path="/sys/fs/cgroup",
    )
    seed_eligible(profiles_root, "profile.codex")

    from agent_harness.contracts import GlobalInstructionBundle, ProductTaskCancellationRequest
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.providers.codex.launch import list_profile_units

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    provider_settings = resources.provider_runtime_observation.settings
    assert provider_settings is not None
    scope_settings = provider_settings.scope
    project_id = "project.alpha"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-systemd-test",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id="snapshot.installed-systemd-test",
        created_at=datetime.now(UTC),
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductSystemdFakeComposition(),
    )
    try:
        started = controller.start(
            _runtime_command("command.installed-systemd-test.start", "START", 0)
        )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        first_owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        runner = next(
            binding.runner for binding in resources.bindings if binding.project_id == project_id
        )
        assert isinstance(runner, ProductRunner)
        task_key = asyncio.run(
            runner.submit(
                task_id="task.installed-systemd-test",
                goal="Complete one local fake Codex Task.",
                acceptance_criteria=("The fake Task reaches its normal review state.",),
                snapshot_id="snapshot.installed-systemd-test",
            )
        )
        profile_home = profiles_root / "profile.codex" / "codex"
        ready_marker = profile_home / ".agent-harness-offline-cancel-ready"
        interrupt_marker = profile_home / ".agent-harness-offline-cancel-interrupted"
        if cancel_active_turn:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    if ready_marker.read_bytes() == b"ready\n":
                        break
                except FileNotFoundError:
                    pass
                time.sleep(0.05)
            assert ready_marker.read_bytes() == b"ready\n"
            request = ProductTaskCancellationRequest(
                project_id=project_id,
                task_id=task_key.task_id,
                client_request_id="request.installed-systemd-test-cancel",
            )
            queued = resources.task_cancellations.register(
                request.canonical_request_json.encode("ascii")
            )
            assert queued.request == request
            assert queued.receipt.request_status == "REQUESTED"
        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        assert stored is not None
        assert stored.task.state == ("CANCELLED" if cancel_active_turn else "WAITING_FOR_APPROVAL")

        if not cancel_active_turn:
            scope = stored.current_run
            assert scope is not None
            normal_run = resources.execution.get_run_bundle(scope)
            assert normal_run is not None
            assert len(normal_run.bundle.attempts) == 1
            normal_invocation = resources.invocations.get_invocation_for_attempt(
                scope, normal_run.bundle.attempts[0].attempt_id
            )
            assert normal_invocation is not None and normal_invocation.receipt is not None
            assert normal_invocation.plan.request.timeout_seconds == 1800

        if cancel_active_turn:
            assert stored.closure is not None
            assert interrupt_marker.read_bytes() == b"ready\n"
            scope = stored.current_run
            assert scope is not None
            cancelled_run = resources.execution.get_run_bundle(scope)
            assert cancelled_run is not None
            assert cancelled_run.bundle.run.state == "CANCELLED"
            assert len(cancelled_run.bundle.attempts) == 1
            attempt = cancelled_run.bundle.attempts[0]
            assert attempt.outcome == "CANCELLED"
            assert len(cancelled_run.bundle.steps) == 1
            assert cancelled_run.bundle.steps[0].state == "CANCELLED"
            invocation = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
            assert invocation is not None and invocation.receipt is not None
            result = invocation.receipt.response.exchange.result
            assert result is not None
            assert result.outcome == "CANCELLED"
            assert result.process_terminated is True
            queued_after = resources.task_cancellations.get_by_identity(
                project_id,
                task_key.task_id,
                "request.installed-systemd-test-cancel",
            )
            assert queued_after == queued

        active_page = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert active_page.next_cursor is None and len(active_page.records) == 2
        for record in active_page.records:
            observed = json.loads(record.events[0].event_payload)
            retained_intent = json.loads(record.intent.intent_payload)
            assert observed["unit_name"] == record.intent.unit_name
            assert observed["control_group"] == retained_intent["expected_control_group"]
            assert observed["control_group"].endswith("/codex.slice/" + record.intent.unit_name)
        if cancel_active_turn:
            task_uses = [
                record
                for record in active_page.records
                if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
            ]
            assert len(task_uses) == 1
            assert [event.event_kind for event in task_uses[0].events] == ["OBSERVED"]
            assert task_uses[0].intent.unit_name not in asyncio.run(
                list_profile_units(scope_settings, "profile.codex")
            )
            ready_marker.unlink(missing_ok=True)
            interrupt_marker.unlink(missing_ok=True)

        stopped = controller.stop(
            _runtime_command("command.installed-systemd-test.stop", "STOP", 1)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
        assert asyncio.run(list_profile_units(scope_settings, "profile.codex")) == ()
        drained = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert drained.next_cursor is None and len(drained.records) == 2
        for record in drained.records:
            # A clean STOP appends no PROVEN_EMPTY: the accepted protocol keeps that event for
            # prior-generation recovery and the active Task-boundary pass. The real-host V2
            # PROVEN_EMPTY evidence is asserted in test_systemd_manager_attestation_host.py.
            assert [event.event_kind for event in record.events] == ["OBSERVED"]

        restarted = controller.start(
            _runtime_command("command.installed-systemd-test.restart", "START", 1)
        )
        assert restarted.wait_status == "RESOLVED"
        assert restarted.command is not None and restarted.command.outcome == "SUCCEEDED"
        second_owner = (
            restarted.inspection.head.owner if restarted.inspection.head is not None else None
        )
        assert second_owner is not None and second_owner.identity.generation == 2
        assert second_owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        final_stop = controller.stop(
            _runtime_command("command.installed-systemd-test.final-stop", "STOP", 2)
        )
        assert final_stop.wait_status == "RESOLVED"
        assert final_stop.command is not None and final_stop.command.outcome == "SUCCEEDED"
    finally:
        if cancel_active_turn:
            ready_marker.unlink(missing_ok=True)
            interrupt_marker.unlink(missing_ok=True)
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)
        if USER_MANAGER_AVAILABLE:
            stop_units("profile.codex")


@pytest.mark.skipif(
    not USER_MANAGER_AVAILABLE or not PIDFD_OPEN_AVAILABLE or not MANAGER_CONTEXT_AVAILABLE,
    reason="requires a real user systemd manager and pidfd support",
)
def test_installed_wheel_systemd_fake_owner_times_out_active_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed wheel")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    systemd_tools = {
        name: shutil.which(name) for name in ("systemd-run", "systemctl", "busctl", "env")
    }
    if any(path is None for path in systemd_tools.values()):
        pytest.skip("installed-wheel systemd test requires the local systemd tools")
    copied_systemd_tools = tmp_path / "systemd-tools"
    copied_systemd_tools.mkdir(mode=0o700)
    copied_binaries: dict[str, str] = {}
    for name, source_value in systemd_tools.items():
        assert source_value is not None
        source = str(Path(source_value).resolve(strict=True))
        destination = copied_systemd_tools / name
        shutil.copyfile(source, destination)
        destination.chmod(Path(source).stat().st_mode & 0o777)
        copied_binaries[name] = str(destination)

    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex, wait_for_cancel=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
        systemd_run_binary=copied_binaries["systemd-run"],
        systemctl_binary=copied_binaries["systemctl"],
        busctl_binary=copied_binaries["busctl"],
        env_binary=copied_binaries["env"],
        runtime_directory=f"/run/user/{os.getuid()}",
        cgroup_root_path="/sys/fs/cgroup",
    )
    seed_eligible(profiles_root, "profile.codex")

    from agent_harness.contracts import GlobalInstructionBundle
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.providers.codex.launch import list_profile_units
    from agent_harness.state.product_catalog import ProjectRunnerLimits

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    provider_settings = resources.provider_runtime_observation.settings
    assert provider_settings is not None
    scope_settings = provider_settings.scope
    project_id = "project.alpha"
    limits = ProjectRunnerLimits(
        project_id=project_id,
        settings_revision=1,
        max_attempts_per_step=1,
    )
    resources.catalog.put_limits(limits, None)
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-systemd-timeout-test",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id="snapshot.installed-systemd-timeout-test",
        created_at=datetime.now(UTC),
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductSystemdFakeComposition(),
    )
    profile_home = profiles_root / "profile.codex" / "codex"
    ready_marker = profile_home / ".agent-harness-offline-cancel-ready"
    interrupt_marker = profile_home / ".agent-harness-offline-cancel-interrupted"
    timeout_bootstrap = f"""from dataclasses import replace
from pathlib import Path
import sys
from agent_harness.runtime import product_generation
expected_codex_binary = Path({str(fake_codex)!r})
original_compose = product_generation.compose_codex_runner
def compose_with_short_timeout(settings, *args, **kwargs):
    assert settings.codex_binary == expected_codex_binary
    composition = original_compose(settings, *args, **kwargs)
    runner_settings = replace(composition.runner_settings, attempt_timeout_seconds=15)
    return replace(composition, runner_settings=runner_settings)
product_generation.compose_codex_runner = compose_with_short_timeout
sys.argv = ["product_systemd_test_owner_process", *sys.argv[1:]]
from agent_harness.runtime.product_systemd_test_owner_process import main
raise SystemExit(main())
"""
    original_popen = subprocess.Popen

    def timeout_owner_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if (
            isinstance(args, (list, tuple))
            and len(args) > 3
            and list(args[1:4])
            == ["-I", "-m", "agent_harness.runtime.product_systemd_test_owner_process"]
        ):
            args = [args[0], "-I", "-c", timeout_bootstrap, *args[4:]]
        return original_popen(args, *pargs, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", timeout_owner_popen)
    try:
        start_command = _runtime_command(
            "command.installed-systemd-timeout.start", "START", 0, seconds=60
        )
        started = controller.start(start_command)
        assert started.spawned_candidate
        start_deadline = time.monotonic() + 45
        while started.wait_status == "TIMED_OUT" and time.monotonic() < start_deadline:
            assert started.command is not None
            assert started.command.outcome in ("PENDING", "SUCCEEDED")
            started = controller.start(start_command)
            assert not started.spawned_candidate
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        first_owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
        runner = next(
            binding.runner for binding in resources.bindings if binding.project_id == project_id
        )
        assert isinstance(runner, ProductRunner)
        task_key = asyncio.run(
            runner.submit(
                task_id="task.installed-systemd-timeout",
                goal="Hold one local fake Codex turn until its request timeout.",
                acceptance_criteria=("The active fake turn times out exactly once.",),
                snapshot_id="snapshot.installed-systemd-timeout-test",
            )
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                if ready_marker.read_bytes() == b"ready\n":
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.05)
        assert ready_marker.read_bytes() == b"ready\n"

        deadline = time.monotonic() + 60
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        assert stored is not None and stored.task.state == "FAILED"
        assert stored.closure is not None and stored.closure.run_state == "FAILED"
        assert stored.review is None
        assert interrupt_marker.read_bytes() == b"ready\n"
        scope = stored.current_run
        assert scope is not None
        failed_run = resources.execution.get_run_bundle(scope)
        assert failed_run is not None
        assert failed_run.bundle.run.state == "FAILED"
        assert len(failed_run.bundle.steps) == 1
        step = failed_run.bundle.steps[0]
        assert step.state == "FAILED" and step.finished_at is not None
        assert len(failed_run.bundle.attempts) == 1
        attempt = failed_run.bundle.attempts[0]
        assert attempt.outcome == "FAILED"
        assert attempt.started_at is not None and attempt.finished_at is not None
        invocation = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
        assert invocation is not None and invocation.receipt is not None
        assert invocation.plan.request.timeout_seconds == 15
        result = invocation.receipt.response.exchange.result
        assert result is not None
        assert result.outcome == "FAILED"
        assert result.error is not None and result.error.kind == "TIMEOUT"
        assert result.effects == "NONE"
        assert result.process_terminated is True
        assert result.started_at is not None and result.finished_at is not None
        assert invocation.receipt.response.actions == ()

        process_uses = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert process_uses.next_cursor is None
        task_uses = [
            record
            for record in process_uses.records
            if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
        ]
        assert len(task_uses) == 1
        task_use = task_uses[0]
        task_use_intent = json.loads(task_use.intent.intent_payload)
        assert task_use_intent["invocation_key"] == invocation.key.model_dump(mode="json")
        assert task_use.intent.unit_name.endswith(".scope")
        assert [event.event_kind for event in task_use.events] == ["OBSERVED"]
        assert task_use.intent.unit_name not in asyncio.run(
            list_profile_units(scope_settings, "profile.codex")
        )

        stopped = controller.stop(
            _runtime_command("command.installed-systemd-timeout.stop", "STOP", 1)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
        assert asyncio.run(list_profile_units(scope_settings, "profile.codex")) == ()

        restarted = controller.start(
            _runtime_command("command.installed-systemd-timeout.restart", "START", 1)
        )
        assert restarted.wait_status == "RESOLVED"
        assert restarted.command is not None and restarted.command.outcome == "SUCCEEDED"
        second_owner = (
            restarted.inspection.head.owner if restarted.inspection.head is not None else None
        )
        assert second_owner is not None and second_owner.identity.generation == 2
        reopened_task = resources.tasks.get_task(task_key)
        assert reopened_task == stored
        reopened_run = resources.execution.get_run_bundle(scope)
        assert reopened_run == failed_run
        reopened_invocation = resources.invocations.get_invocation_for_attempt(
            scope, attempt.attempt_id
        )
        assert reopened_invocation == invocation
        assert resources.invocations.list_process_uses(RUNTIME, 2, limit=16).records == ()
        final_stop = controller.stop(
            _runtime_command("command.installed-systemd-timeout.final-stop", "STOP", 2)
        )
        assert final_stop.wait_status == "RESOLVED"
        assert final_stop.command is not None and final_stop.command.outcome == "SUCCEEDED"
    finally:
        ready_marker.unlink(missing_ok=True)
        interrupt_marker.unlink(missing_ok=True)
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)
        if USER_MANAGER_AVAILABLE:
            stop_units("profile.codex")


def test_installed_wheel_private_active_task_stop_and_interrupted_recovery(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    from agent_harness.contracts import GlobalInstructionBundle, ProductTaskResumeRequest
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-active-recovery",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id="snapshot.installed-active-recovery",
        created_at=datetime.now(UTC),
    )

    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    queued_task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-active-recovery",
            goal="Complete one local fake Codex Task.",
            acceptance_criteria=("The offline fake Task reaches its normal review state.",),
            snapshot_id="snapshot.installed-active-recovery",
        )
    )
    resume_request = ProductTaskResumeRequest(
        project_id=project_id,
        task_id=queued_task_key.task_id,
        client_request_id="request.installed-active-recovery",
    )
    queued_resume = resources.task_resumes.register(
        resume_request.canonical_request_json.encode("ascii")
    )

    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        started = controller.start(
            _runtime_command("command.installed-active-recovery.start", "START", 0)
        )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        first_owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_V1"

        def wait_for_review_state(task_key: Any) -> Any:
            deadline = time.monotonic() + 30
            stored = None
            while time.monotonic() < deadline:
                stored = resources.tasks.get_task(task_key)
                if stored is not None and stored.task.state in (
                    "WAITING_FOR_APPROVAL",
                    "COMPLETED",
                    "FAILED",
                    "CANCELLED",
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("the installed private fake Task did not reach a terminal review state")
            assert stored is not None
            assert stored.task.state == "WAITING_FOR_APPROVAL"

            return stored

        def submit_and_wait(task_id: str) -> Any:
            task_key = asyncio.run(
                runner.submit(
                    task_id=task_id,
                    goal="Complete one local fake Codex Task.",
                    acceptance_criteria=("The offline fake Task reaches its normal review state.",),
                    snapshot_id="snapshot.installed-active-recovery",
                )
            )
            wait_for_review_state(task_key)
            return task_key

        task_key = queued_task_key
        first_task_state = wait_for_review_state(task_key)
        delivered_resume = resources.task_resumes.get_by_identity(
            project_id, task_key.task_id, resume_request.client_request_id
        )
        assert delivered_resume is not None
        assert delivered_resume.receipt.delivery_state == "DELIVERED"
        assert delivered_resume.receipt.request_sha256 == queued_resume.receipt.request_sha256
        assert delivered_resume.receipt.latest_claim_id is not None
        assert delivered_resume.receipt.latest_claim_event_kind == "DELIVERED"
        first_claim = resources.task_resumes.get_claim(
            project_id,
            task_key.task_id,
            resume_request.client_request_id,
            delivered_resume.receipt.latest_claim_id,
        )
        assert first_claim is not None
        assert [event.event_kind for event in first_claim.events] == ["ADMITTED", "DELIVERED"]
        assert first_task_state.task.state == "WAITING_FOR_APPROVAL"
        stopped_first = controller.stop(
            _runtime_command("command.installed-active-recovery.active-stop", "STOP", 1)
        )
        assert stopped_first.wait_status == "RESOLVED"
        assert stopped_first.command is not None and stopped_first.command.outcome == "SUCCEEDED"
        assert stopped_first.child_exit_code == 0
        assert stopped_first.inspection.lock_status == "AVAILABLE"
        first_page = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert first_page.next_cursor is None
        assert len(first_page.records) == 2
        assert all(
            len(record.events) == 1 and record.events[0].event_kind == "OBSERVED"
            for record in first_page.records
        )

        restarted = controller.start(
            _runtime_command("command.installed-active-recovery.second-start", "START", 1)
        )
        assert restarted.wait_status == "RESOLVED"
        assert restarted.command is not None and restarted.command.outcome == "SUCCEEDED"
        second_owner = (
            restarted.inspection.head.owner if restarted.inspection.head is not None else None
        )
        assert second_owner is not None and second_owner.state == "RUNNING"
        assert second_owner.identity.generation == 2

        second_task_key = submit_and_wait("task.installed-active-recovery.second")

        second_process = controller._candidates[-1].process
        second_process.terminate()
        assert second_process.wait(timeout=10) is not None

        inventory = profiles_root / "profile.codex" / ".offline-process-use"
        unknown_entry = inventory / "unknown.txt"
        unknown_entry.write_text("unknown process inventory entry", encoding="ascii")
        retry = _runtime_command("command.installed-active-recovery.retry", "START", 2)
        refused = controller.start(retry)
        assert refused.command is not None and refused.command.outcome == "PENDING"
        assert refused.wait_status != "RESOLVED"
        refused_head = refused.inspection.head
        assert refused_head is not None
        assert refused_head.owner is not None
        assert refused_head.owner.state == "RECOVERY_REQUIRED"
        assert refused_head.owner.identity.generation == 2
        assert refused_head.last_generation == 2
        assert refused.inspection.lock_status == "AVAILABLE"
        refused_page = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert refused_page.next_cursor is None
        assert len(refused_page.records) == 2
        assert all(
            len(record.events) == 1 and record.events[0].event_kind == "OBSERVED"
            for record in refused_page.records
        )
        for task_id in (task_key, second_task_key):
            task_after_refusal = resources.tasks.get_task(task_id)
            assert task_after_refusal is not None
            assert task_after_refusal.task.state == "WAITING_FOR_APPROVAL"
        unknown_entry.unlink()

        recovered = controller.start(retry)
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        third_owner = (
            recovered.inspection.head.owner if recovered.inspection.head is not None else None
        )
        assert third_owner is not None and third_owner.state == "RUNNING"
        assert third_owner.identity.generation == 3

        page = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert page.next_cursor is None
        assert len(page.records) == 2
        assert all(
            len(record.events) == 2 and record.events[-1].event_kind == "PROVEN_EMPTY"
            for record in page.records
        )
        purposes = {json.loads(record.intent.intent_payload)["purpose"] for record in page.records}
        assert purposes == {"TASK_ATTEMPT", "QUOTA_OBSERVATION"}
        first_task = resources.tasks.get_task(task_key)
        assert first_task is not None
        assert first_task.task.state == "WAITING_FOR_APPROVAL"
        recovered_task = resources.tasks.get_task(second_task_key)
        assert recovered_task is not None
        assert recovered_task.task.state == "WAITING_FOR_APPROVAL"

        stopped = controller.stop(
            _runtime_command("command.installed-active-recovery.final-stop", "STOP", 3)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


def _exercise_installed_wheel_ack_loss_recovery(
    tmp_path: Path,
    *,
    method: Literal["thread/start", "turn/start", "authorized-action", "unknown-unit"],
    include_runnable_task: bool = False,
    crash_after_task_proof: bool = False,
    stop_during_partial_scan: bool = False,
) -> None:
    # "authorized-action" is a turn/start whose in-flight Attempt also holds one journaled ALLOW
    # decision with no settled outcome; the generation 1 owner dies while the fake AppServer holds.
    # "unknown-unit" is the turn/start case plus a live inventory row that no retained
    # process-use intent names, present while the first recovery START runs.
    assert not include_runnable_task or method == "authorized-action"
    assert not crash_after_task_proof or include_runnable_task
    assert not stop_during_partial_scan or include_runnable_task
    request_method = "thread/start" if method == "thread/start" else "turn/start"
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(
        fake_codex, turn_start_ack_loss_test=method in ("turn/start", "unknown-unit")
    )
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )
    if method == "authorized-action":
        seed_eligible(profiles_root, "profile.codex")

    from agent_harness.contracts import GlobalInstructionBundle, ProductTaskResumeRequest
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id=f"global.{method.replace('/', '-')}-ack-loss",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id=f"snapshot.{method.replace('/', '-')}-ack-loss",
        created_at=datetime.now(UTC),
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    task_key = asyncio.run(
        runner.submit(
            task_id=f"task.{method.replace('/', '-')}-ack-loss",
            goal="Complete one local fake Codex Task.",
            acceptance_criteria=("The offline fake Task reaches its normal review state.",),
            snapshot_id=f"snapshot.{method.replace('/', '-')}-ack-loss",
        )
    )
    resume_request = ProductTaskResumeRequest(
        project_id=project_id,
        task_id=task_key.task_id,
        client_request_id=f"request.{method.replace('/', '-')}-ack-loss",
    )
    resources.task_resumes.register(resume_request.canonical_request_json.encode("ascii"))

    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    ordered_identity_bootstrap = r"""import sys
from agent_harness.providers.codex import process_use_launch
from agent_harness.providers.codex.launch import unit_name
from agent_harness.providers.codex.process_use import ProcessUseUnitIdentity
original_identity = process_use_launch.new_process_use_unit_identity
prefixes = iter(("f", "0"))
def ordered_identity(profile_id):
    original = original_identity(profile_id)
    token = "p" + next(prefixes) + original.launch_token[2:]
    return ProcessUseUnitIdentity(
        process_use_id="codex.process-use." + token,
        launch_token=token,
        unit_name=unit_name(profile_id, token) + ".scope",
    )
process_use_launch.new_process_use_unit_identity = ordered_identity
sys.argv = ["product_offline_owner_process", *sys.argv[2:]]
from agent_harness.runtime.product_offline_owner_process import main
raise SystemExit(main())
"""
    thread_start_bootstrap = r"""import json, os, sys, threading
from pathlib import Path
import agent_harness.runtime.product_fake_app_server as server
home = Path(os.environ["CODEX_HOME"])
marker = home / ".agent-harness-offline-thread-start-received"
turn_marker = home / ".agent-harness-offline-thread-case-turn-start-received"
original_handle = server._handle
original_respond = server._respond
hold = {"enabled": False}
def handle(request):
    if request.get("method") == "thread/start":
        try:
            descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            hold["enabled"] = False
        else:
            value = {"pid": os.getpid(), "request": request}
            payload = (
                json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            directory_fd = os.open(home, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            hold["enabled"] = True
    elif request.get("method") == "turn/start":
        try:
            descriptor = os.open(turn_marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(b"turn/start received\n")
                stream.flush()
                os.fsync(stream.fileno())
    return original_handle(request)
def respond(request_id, result):
    if hold["enabled"] and isinstance(result, dict) and "thread" in result:
        threading.Event().wait()
    return original_respond(request_id, result)
server._handle = handle
server._respond = respond
sys.argv = ["product_fake_app_server", *sys.argv[1:]]
server.main()
"""
    action_hold_bootstrap = r"""import json, os, sys, threading
from pathlib import Path
import agent_harness.runtime.product_fake_app_server as server
home = Path(os.environ["CODEX_HOME"])
marker = home / ".agent-harness-offline-turn-start-received"
request_log = home / ".agent-harness-offline-turn-start-log"
original_handle = server._handle
def append_durably(path, payload, flags):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
def handle(request):
    if request.get("method") != "turn/start":
        return original_handle(request)
    value = {"pid": os.getpid(), "request": request}
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"
    append_durably(request_log, payload, os.O_APPEND)
    try:
        append_durably(marker, payload, os.O_EXCL)
    except FileExistsError:
        return original_handle(request)
    server._respond(
        request.get("id"),
        {"turn": {"id": server._TURN_ID, "items": [], "status": "inProgress"}},
    )
    server._emit(
        {
            "id": "server-approval-1",
            "method": "item/commandExecution/requestApproval",
            "params": {
                "threadId": server._THREAD_ID,
                "turnId": server._TURN_ID,
                "itemId": "item-offline-command",
                "command": "make test",
                "cwd": request["params"].get("cwd"),
                "kind": "command",
            },
        }
    )
    threading.Event().wait()
server._handle = handle
sys.argv = ["product_fake_app_server", *sys.argv[1:]]
server.main()
"""
    action_authorizer_bootstrap = r"""from agent_harness.core.product_runner import ProductRunner
from agent_harness.providers import ActionPolicyDecision
original_runner_init = ProductRunner.__init__
async def allow_fixture_action(_intent):
    return ActionPolicyDecision(allowed=True, reason="installed unknown-effect fixture")
def authorized_runner_init(self, *args, **kwargs):
    if kwargs.get("authorizer") is None:
        kwargs["authorizer"] = allow_fixture_action
    original_runner_init(self, *args, **kwargs)
ProductRunner.__init__ = authorized_runner_init
"""
    if method in ("thread/start", "authorized-action"):
        ordered_identity_bootstrap = ordered_identity_bootstrap.replace(
            'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
            f"""import subprocess
original_popen = subprocess.Popen
def intercept_fake_codex(args, *pargs, **kwargs):
    if isinstance(args, (list, tuple)) and args and args[0] == {str(fake_codex)!r}:
        args = [
            sys.executable, "-I", "-c",
            {(thread_start_bootstrap if method == "thread/start" else action_hold_bootstrap)!r},
            *args[1:],
        ]
    return original_popen(args, *pargs, **kwargs)
subprocess.Popen = intercept_fake_codex
{action_authorizer_bootstrap if method == "authorized-action" else ""}
sys.argv = ["product_offline_owner_process", *sys.argv[2:]]""",
        )
    unit_call_log = tmp_path / "exact-unit-calls.jsonl"
    recovery_gate_entered = tmp_path / "recovery-scan-gate-entered"
    recovery_gate_release = tmp_path / "recovery-scan-gate-release"
    proof_crash_marker = tmp_path / "task-proof-committed-before-owner-death"
    proof_gate_entered = tmp_path / "proof-gate-entered"
    proof_gate_release = tmp_path / "proof-gate-release"
    page_two_entered = tmp_path / "task-page-two-entered"
    page_two_release = tmp_path / "task-page-two-release"
    recovery_gate_bootstrap = ordered_identity_bootstrap
    proof_crash_bootstrap = ordered_identity_bootstrap.replace(
        'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
        "\n".join(
            (
                "from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore",
                "from pathlib import Path",
                "import os",
                f"proof_crash_marker = Path({str(proof_crash_marker)!r})",
                "original_append = SQLiteProviderInvocationStore.append_process_use_event",
                "def exit_after_proof(self, event):",
                "    stored = original_append(self, event)",
                "    if event.event_kind == 'PROVEN_EMPTY':",
                "        proof_crash_marker.write_bytes(b'committed')",
                "        os._exit(86)",
                "    return stored",
                "SQLiteProviderInvocationStore.append_process_use_event = exit_after_proof",
                'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
            )
        ),
    )
    proof_gate_bootstrap = ordered_identity_bootstrap.replace(
        'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
        "\n".join(
            (
                "from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore",
                "from pathlib import Path",
                "import time",
                f"proof_gate_entered = Path({str(proof_gate_entered)!r})",
                f"proof_gate_release = Path({str(proof_gate_release)!r})",
                "original_append = SQLiteProviderInvocationStore.append_process_use_event",
                "def gate_after_proof(self, event):",
                "    stored = original_append(self, event)",
                "    if event.event_kind == 'PROVEN_EMPTY':",
                "        proof_gate_entered.write_bytes(b'entered')",
                "        deadline = time.monotonic() + 30",
                "        while not proof_gate_release.exists() and time.monotonic() < deadline:",
                "            time.sleep(0.01)",
                "        if not proof_gate_release.exists():",
                "            raise TimeoutError('test proof append gate was not released')",
                "    return stored",
                "SQLiteProviderInvocationStore.append_process_use_event = gate_after_proof",
                'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
            )
        ),
    )
    page_two_bootstrap = ordered_identity_bootstrap.replace(
        'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
        "\n".join(
            (
                "from agent_harness.runtime import product_recovery",
                "from agent_harness.state.sqlite_tasks import SQLiteTaskStore",
                "from pathlib import Path",
                "import time",
                "product_recovery._PAGE_SIZE = 1",
                f"page_two_entered = Path({str(page_two_entered)!r})",
                f"page_two_release = Path({str(page_two_release)!r})",
                "original_list = SQLiteTaskStore.list_project_tasks",
                "def pause_page_two(self, project_id, *, after, page_size):",
                "    page = original_list(self, project_id, after=after, page_size=page_size)",
                "    if after is not None:",
                "        page_two_entered.write_bytes(b'entered')",
                "        deadline = time.monotonic() + 30",
                "        while not page_two_release.exists() and time.monotonic() < deadline:",
                "            time.sleep(0.01)",
                "        if not page_two_release.exists():",
                "            raise TimeoutError('test Task page 2 gate was not released')",
                "    return page",
                "SQLiteTaskStore.list_project_tasks = pause_page_two",
                'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
            )
        ),
    )
    unit_call_bootstrap = f"""import json, sys
from pathlib import Path
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
log = Path({str(unit_call_log)!r})
def record(call, intent):
    with log.open("a", encoding="ascii") as stream:
        stream.write(json.dumps({{"call": call, "unit_name": intent.unit_name}}) + "\\n")
original_stop = ProductOfflineComposition.stop_exact_unit
original_observe = ProductOfflineComposition.observe_exact_unit
async def logged_stop(self, intent, *rest):
    record("stop", intent)
    return await original_stop(self, intent, *rest)
async def logged_observe(self, intent, *rest):
    record("observe", intent)
    return await original_observe(self, intent, *rest)
ProductOfflineComposition.stop_exact_unit = logged_stop
ProductOfflineComposition.observe_exact_unit = logged_observe
sys.argv = ["product_offline_owner_process", *sys.argv[2:]]
from agent_harness.runtime.product_offline_owner_process import main
raise SystemExit(main())
"""
    original_popen = subprocess.Popen
    injection = {
        "order_identities": False,
        "log_unit_calls": False,
        "gate_recovery_scan": False,
        "crash_after_task_proof": False,
        "gate_after_proof_append": False,
        "pause_task_page_two": False,
    }

    def ordered_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if (
            (
                injection["order_identities"]
                or injection["log_unit_calls"]
                or injection["gate_recovery_scan"]
                or injection["crash_after_task_proof"]
                or injection["gate_after_proof_append"]
                or injection["pause_task_page_two"]
            )
            and isinstance(args, (list, tuple))
            and len(args) > 3
            and list(args[1:4])
            == ["-I", "-m", "agent_harness.runtime.product_offline_owner_process"]
        ):
            args = [
                sys.executable,
                "-I",
                "-c",
                unit_call_bootstrap
                if injection["log_unit_calls"]
                else recovery_gate_bootstrap
                if injection["gate_recovery_scan"]
                else proof_crash_bootstrap
                if injection["crash_after_task_proof"]
                else proof_gate_bootstrap
                if injection["gate_after_proof_append"]
                else page_two_bootstrap
                if injection["pause_task_page_two"]
                else ordered_identity_bootstrap,
                str(profiles_root),
                *args[4:],
            ]
        return original_popen(args, *pargs, **kwargs)

    frozen_process: tuple[int, int] | None = None
    marker = (
        profiles_root
        / "profile.codex"
        / "codex"
        / (
            ".agent-harness-offline-thread-start-received"
            if method == "thread/start"
            else ".agent-harness-offline-turn-start-received"
        )
    )
    first_generation_turn_marker = (
        profiles_root
        / "profile.codex"
        / "codex"
        / ".agent-harness-offline-thread-case-turn-start-received"
    )
    unknown_process: subprocess.Popen[bytes] | None = None
    try:
        subprocess.Popen = ordered_popen  # type: ignore[misc, assignment]
        injection["order_identities"] = True
        start_command = _runtime_command(
            "command.turn-start-ack-loss.start", "START", 0, seconds=60
        )
        started = controller.start(start_command)
        if method == "authorized-action":
            assert started.spawned_candidate
            start_candidates = [
                candidate
                for candidate in controller._candidates
                if candidate.command_id == start_command.command_id
            ]
            assert len(start_candidates) == 1
            start_deadline = time.monotonic() + 45
            while started.wait_status == "TIMED_OUT" and time.monotonic() < start_deadline:
                assert started.command is not None
                assert started.command.outcome in ("PENDING", "SUCCEEDED")
                started = controller.start(start_command)
                assert not started.spawned_candidate
                start_candidates = [
                    candidate
                    for candidate in controller._candidates
                    if candidate.command_id == start_command.command_id
                ]
                assert len(start_candidates) == 1
        injection["order_identities"] = False
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        first_owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert first_owner is not None and first_owner.state == "RUNNING"
        assert first_owner.identity.generation == 1
        assert first_owner.execution_basis == "CODEX_PROCESS_BOUND_V1"

        retained_marker = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and retained_marker is None:
            try:
                marker_bytes = marker.read_bytes()
                if marker_bytes.endswith(b"\n"):
                    candidate_marker = json.loads(marker_bytes)
                    if (
                        isinstance(candidate_marker, dict)
                        and isinstance(candidate_marker.get("request"), dict)
                        and candidate_marker["request"].get("method") == request_method
                        and type(candidate_marker.get("pid")) is int
                        and candidate_marker["pid"] > 0
                    ):
                        retained_marker = candidate_marker
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            if retained_marker is None:
                time.sleep(0.05)
        assert retained_marker is not None, f"fake AppServer did not durably retain {method}"
        assert retained_marker["request"]["method"] == request_method
        assert retained_marker["pid"] > 0
        inventory_directory = profiles_root / "profile.codex" / ".offline-process-use"
        inventory_deadline = time.monotonic() + 10
        while time.monotonic() < inventory_deadline and frozen_process is None:
            for candidate_entry in inventory_directory.glob("*.json"):
                try:
                    candidate_row = json.loads(candidate_entry.read_bytes())
                except (OSError, json.JSONDecodeError):
                    continue
                if (
                    isinstance(candidate_row, dict)
                    and candidate_row.get("pid") == retained_marker["pid"]
                    and type(candidate_row.get("start_time_ticks")) is int
                ):
                    frozen_process = (
                        candidate_row["pid"],
                        candidate_row["start_time_ticks"],
                    )
                    break
            if frozen_process is None:
                time.sleep(0.05)
        assert frozen_process is not None, "turn-start PID has no retained exact process identity"
        assert offline_composition._process_status(*frozen_process) == "LIVE"

        before_task = resources.tasks.get_task(task_key)
        assert before_task is not None and before_task.task.state == "RUNNING"
        scope = before_task.current_run
        assert scope is not None
        before_run = resources.execution.get_run_bundle(scope)
        assert before_run is not None and len(before_run.bundle.attempts) == 1
        original_attempt = before_run.bundle.attempts[0]
        assert original_attempt.outcome == "PENDING"
        if method == "authorized-action":
            authorized_entries: tuple[Any, ...] = ()
            action_deadline = time.monotonic() + 30
            while time.monotonic() < action_deadline:
                authorized_entries = resources.invocations.get_live_actions_for_attempt(
                    scope, original_attempt.attempt_id
                )
                if any(
                    item.kind == "DECISION"
                    and item.decision is not None
                    and item.decision.allowed is True
                    for item in authorized_entries
                ):
                    break
                time.sleep(0.05)
            assert [item.kind for item in authorized_entries] == ["INTENT", "DECISION"]
            authorized_action_id = authorized_entries[0].intent.action_id
            assert authorized_entries[1].intent.action_id == authorized_action_id
            assert authorized_entries[1].decision is not None
            assert authorized_entries[1].decision.allowed is True
        second_task_key = None
        second_scope = None
        before_second_run = None
        if include_runnable_task:
            second_task_key = asyncio.run(
                runner.submit(
                    task_id="task.p3-multitask-independent",
                    goal="Complete an unrelated local fake Codex Task.",
                    acceptance_criteria=("The unrelated fake Task reaches review.",),
                    snapshot_id=f"snapshot.{method.replace('/', '-')}-ack-loss",
                )
            )
            second_task = resources.tasks.get_task(second_task_key)
            assert second_task is not None and second_task.task.state == "RUNNING"
            second_scope = second_task.current_run
            assert second_scope is not None
            before_second_run = resources.execution.get_run_bundle(second_scope)
            assert before_second_run is not None
            assert before_second_run.bundle.steps == ()
            assert before_second_run.bundle.attempts == ()
        original_invocation = resources.invocations.get_invocation_for_attempt(
            scope, original_attempt.attempt_id
        )
        assert original_invocation is not None
        assert original_invocation.phase == (
            "PLANNED" if method == "thread/start" else "DISPATCHED"
        )
        if method == "thread/start":
            assert not first_generation_turn_marker.exists()
        assert original_invocation.receipt is None
        original_key = original_invocation.key
        original_plan = original_invocation.plan

        generation_one = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert generation_one.next_cursor is None
        before_process_use_records = generation_one.records
        assert [
            json.loads(record.intent.intent_payload)["purpose"]
            for record in before_process_use_records
        ] == ["TASK_ATTEMPT", "QUOTA_OBSERVATION"]
        task_uses = [
            record
            for record in generation_one.records
            if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
        ]
        assert len(task_uses) == 1
        old_task_use = task_uses[0]
        if include_runnable_task:
            recovery_gate_bootstrap = ordered_identity_bootstrap.replace(
                'sys.argv = ["product_offline_owner_process", *sys.argv[2:]]',
                f"""from pathlib import Path
import time
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
gate_entered = Path({str(recovery_gate_entered)!r})
gate_release = Path({str(recovery_gate_release)!r})
original_stop = ProductOfflineComposition.stop_exact_unit
async def gated_stop(self, intent, *rest):
    if intent.unit_name == {old_task_use.intent.unit_name!r}:
        gate_entered.write_bytes(b"entered\\n")
        deadline = time.monotonic() + 30
        while not gate_release.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not gate_release.exists():
            raise TimeoutError("test recovery scan gate was not released")
    return await original_stop(self, intent, *rest)
ProductOfflineComposition.stop_exact_unit = gated_stop
sys.argv = ["product_offline_owner_process", *sys.argv[2:]]""",
            )
            assert recovery_gate_bootstrap != ordered_identity_bootstrap
        assert old_task_use.events[-1].event_kind == "OBSERVED"
        inventory_entry = (
            profiles_root
            / "profile.codex"
            / ".offline-process-use"
            / f"{old_task_use.intent.unit_name}.json"
        )
        assert inventory_entry.is_file()
        inventory_row = json.loads(inventory_entry.read_bytes())
        assert inventory_row["process_use_id"] == old_task_use.intent.process_use_id
        assert inventory_row["unit_name"] == old_task_use.intent.unit_name
        assert inventory_row["pid"] == retained_marker["pid"]
        old_process_start_time = inventory_row["start_time_ticks"]
        assert frozen_process == (retained_marker["pid"], old_process_start_time)
        assert (
            offline_composition._process_status(retained_marker["pid"], old_process_start_time)
            == "LIVE"
        )

        old_process = controller._candidates[-1].process
        old_owner_pid = old_process.pid
        old_process.kill()
        old_process.wait(timeout=10)
        abandoned = controller.inspect(started.command.command.command_id)
        assert abandoned.process is not None and abandoned.process.status == "ABSENT"
        assert abandoned.lock_status == "AVAILABLE"
        recovered_lock_probe = LocalOwnerLock(root).acquire()
        recovered_lock_probe.close()
        assert (
            offline_composition._process_status(retained_marker["pid"], old_process_start_time)
            == "LIVE"
        )
        assert inventory_entry.is_file(), "old Task unit inventory vanished before recovery"
        assert resources.tasks.get_task(task_key) == before_task
        assert resources.execution.get_run_bundle(scope) == before_run
        assert (
            resources.invocations.get_invocation_for_attempt(scope, original_attempt.attempt_id)
            == original_invocation
        )

        retry = _runtime_command(
            f"command.{method.replace('/', '-')}-ack-loss.recover", "START", 1, seconds=60
        )
        if method == "unknown-unit":
            # A live fixture unit that no retained process-use intent names: Harness-prefixed and
            # valid for this capsule, but never journaled by this Runtime.
            from agent_harness.providers.codex.process_use import new_process_use_unit_identity

            stranger = new_process_use_unit_identity("profile.codex")
            unknown_process = subprocess.Popen(
                ["sleep", "600"], start_new_session=True, close_fds=True
            )
            unknown_start_ticks = offline_composition._process_start_time(unknown_process.pid)
            unknown_row = dict(inventory_row)
            unknown_row.update(
                {
                    "unit_name": stranger.unit_name,
                    "process_use_id": stranger.process_use_id,
                    "launch_token": stranger.launch_token,
                    "pid": unknown_process.pid,
                    "start_time_ticks": unknown_start_ticks,
                    "invocation_id": hashlib.sha256(
                        f"{stranger.process_use_id}:{unknown_process.pid}".encode("ascii")
                    ).hexdigest()[:32],
                    "control_group": inventory_row["control_group"].replace(
                        old_task_use.intent.unit_name, stranger.unit_name
                    ),
                }
            )
            unknown_entry = inventory_directory / f"{stranger.unit_name}.json"
            unknown_entry.write_bytes(
                json.dumps(unknown_row, sort_keys=True, separators=(",", ":")).encode("ascii")
            )
            unknown_bytes = unknown_entry.read_bytes()
            assert stranger.process_use_id not in {
                record.intent.process_use_id for record in before_process_use_records
            }
            injection["log_unit_calls"] = True
            refused = controller.start(retry)
            injection["log_unit_calls"] = False
            assert refused.command is not None and refused.command.outcome == "PENDING"
            assert refused.wait_status != "RESOLVED"
            refused_head = refused.inspection.head
            assert refused_head is not None and refused_head.owner is not None
            assert refused_head.owner.state == "RECOVERY_REQUIRED"
            assert refused_head.owner.identity.generation == 1
            assert refused_head.last_generation == 1
            assert refused.inspection.lock_status == "AVAILABLE"
            # The unknown unit is neither observed as owned nor stopped, and stays live.
            assert unknown_entry.read_bytes() == unknown_bytes
            assert unknown_process.poll() is None
            assert (
                offline_composition._process_status(unknown_process.pid, unknown_start_ticks)
                == "LIVE"
            )
            calls = [
                json.loads(line) for line in unit_call_log.read_text(encoding="ascii").splitlines()
            ]
            assert {item["unit_name"] for item in calls} == {old_task_use.intent.unit_name}
            assert [item["unit_name"] for item in calls if item["call"] == "stop"] == [
                old_task_use.intent.unit_name
            ]
            assert all(item["unit_name"] != stranger.unit_name for item in calls)
            assert offline_composition._process_status(*frozen_process) == "ABSENT"
            # No process-use proof, Task, Run or Invocation fact changes while fenced.
            fenced_page = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
            assert fenced_page.records == before_process_use_records
            assert resources.tasks.get_task(task_key) == before_task
            assert resources.execution.get_run_bundle(scope) == before_run
            assert (
                resources.invocations.get_invocation_for_attempt(scope, original_attempt.attempt_id)
                == original_invocation
            )
            unknown_process.kill()
            unknown_process.wait(timeout=10)
            unknown_entry.unlink()
        if stop_during_partial_scan:
            assert second_task_key is not None and second_scope is not None
            assert before_second_run is not None
            injection["pause_task_page_two"] = True
            stop_command = _runtime_command(
                "command.authorized-action-multitask.stop-during-scan", "STOP", 2, seconds=60
            )
            with ThreadPoolExecutor(max_workers=2) as executor:
                recovery_future = executor.submit(controller.start, retry)
                try:
                    gate_deadline = time.monotonic() + 30
                    while not page_two_entered.exists() and time.monotonic() < gate_deadline:
                        time.sleep(0.01)
                    assert page_two_entered.read_bytes() == b"entered"
                    assert not recovery_future.done()

                    first_page_task = resources.tasks.get_task(task_key)
                    assert first_page_task is not None
                    assert first_page_task.task.state == "RECOVERING"
                    first_page_run = resources.execution.get_run_bundle(scope)
                    assert first_page_run is not None
                    assert len(first_page_run.bundle.attempts) == 1
                    assert first_page_run.bundle.attempts[0].outcome == "UNKNOWN"
                    assert [
                        (item.intent.action_id, item.outcome)
                        for item in first_page_run.bundle.actions
                        if item.intent.attempt_id == original_attempt.attempt_id
                    ] == [(authorized_action_id, "UNKNOWN")]
                    page_two_task = resources.tasks.get_task(second_task_key)
                    assert page_two_task is not None
                    assert page_two_task.task.state == "RUNNING"
                    assert page_two_task.current_run == second_scope
                    page_two_run = resources.execution.get_run_bundle(second_scope)
                    assert page_two_run == before_second_run
                    page_two_invocations = resources.invocations.list_process_uses(
                        RUNTIME, 1, limit=16
                    )
                    assert page_two_invocations.next_cursor is None
                    assert len(page_two_invocations.records) == len(before_process_use_records)
                    for record in page_two_invocations.records:
                        assert [event.event_kind for event in record.events] == [
                            "OBSERVED",
                            "PROVEN_EMPTY",
                        ]
                    turn_start_log = (
                        profiles_root
                        / "profile.codex"
                        / "codex"
                        / ".agent-harness-offline-turn-start-log"
                    )
                    requests_before_stop = [
                        json.loads(line) for line in turn_start_log.read_bytes().splitlines()
                    ]
                    assert len(requests_before_stop) == 1
                    assert requests_before_stop[0]["pid"] == retained_marker["pid"]

                    stop_future = executor.submit(controller.stop, stop_command)
                    waiting_stop = stop_future.result(timeout=10)
                    assert waiting_stop.wait_status == "TIMED_OUT"
                    assert waiting_stop.command is not None
                    assert waiting_stop.command.command == stop_command
                    assert waiting_stop.command.outcome == "PENDING"
                    waiting_head = resources.control.get_head()
                    assert waiting_head.last_generation == 1
                    assert waiting_head.owner is not None
                    assert waiting_head.owner.identity == first_owner.identity
                    assert waiting_head.owner.state == "RECOVERY_REQUIRED"
                    assert waiting_head.stop_command is None
                    assert resources.control.get_command(stop_command.command_id) == (
                        waiting_stop.command
                    )
                    stopped_inspection = controller.inspect(stop_command.command_id)
                    assert stopped_inspection.process is not None
                    assert stopped_inspection.process.status == "ABSENT"
                    assert stopped_inspection.lock_status == "CONTENDED"
                    pending_start = recovery_future.result(timeout=1)
                    assert pending_start.wait_status == "TIMED_OUT"
                    assert pending_start.command is not None
                    assert pending_start.command.outcome == "PENDING"
                    assert len(controller._candidates) == 1
                    assert controller._candidates[0].process.pid != old_owner_pid
                    assert controller._candidates[0].process.poll() is None
                    assert resources.tasks.get_task(task_key) == first_page_task
                    assert resources.execution.get_run_bundle(scope) == first_page_run
                    assert resources.tasks.get_task(second_task_key) == page_two_task
                    assert resources.execution.get_run_bundle(second_scope) == page_two_run
                    assert [
                        json.loads(line) for line in turn_start_log.read_bytes().splitlines()
                    ] == requests_before_stop
                finally:
                    page_two_release.write_bytes(b"released")
                recovery_future.result(timeout=1)
                recovered = controller.start(retry)
                recovery_deadline = time.monotonic() + 45
                while recovered.wait_status == "TIMED_OUT" and time.monotonic() < recovery_deadline:
                    assert recovered.command is not None
                    assert recovered.command.outcome in ("PENDING", "SUCCEEDED")
                    recovered = controller.start(retry)
                    assert not recovered.spawned_candidate
                stopped = controller.stop(stop_command)
                stop_deadline = time.monotonic() + 15
                while stopped.wait_status == "TIMED_OUT" and time.monotonic() < stop_deadline:
                    assert stopped.command is not None
                    assert stopped.command.outcome in ("PENDING", "SUCCEEDED")
                    stopped = controller.stop(stop_command)
            injection["pause_task_page_two"] = False

            assert recovered.wait_status == "RESOLVED"
            assert recovered.command is not None
            assert stopped.wait_status == "RESOLVED"
            assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
            assert stopped.child_exit_code == 0
            assert stopped.inspection.lock_status == "AVAILABLE"
            stopped_inspection = controller.inspect(stop_command.command_id)
            assert stopped_inspection.lock_status == "AVAILABLE"
            stopped_head = stopped_inspection.head
            assert stopped_head is not None
            assert stopped_head.last_generation == 2
            assert stopped_head.owner is not None
            assert stopped_head.owner.identity.generation == 2
            assert stopped_head.owner.state == "STOPPED"
            assert stopped_head.stop_command is None
            assert stopped_inspection.process is not None
            assert stopped_inspection.process.status == "ABSENT"

            final_task_a = resources.tasks.get_task(task_key)
            assert final_task_a is not None and final_task_a.task.state == "RECOVERING"
            final_run_a = resources.execution.get_run_bundle(scope)
            assert final_run_a is not None
            assert len(final_run_a.bundle.attempts) == 1
            assert final_run_a.bundle.attempts[0].outcome == "UNKNOWN"
            assert [
                (item.intent.action_id, item.outcome)
                for item in final_run_a.bundle.actions
                if item.intent.attempt_id == original_attempt.attempt_id
            ] == [(authorized_action_id, "UNKNOWN")]
            final_task_b = resources.tasks.get_task(second_task_key)
            assert final_task_b is not None and final_task_b.task.state == "RUNNING"
            assert final_task_b.current_run == second_scope
            final_run_b = resources.execution.get_run_bundle(second_scope)
            assert final_run_b == before_second_run
            final_proofs = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
            assert final_proofs.next_cursor is None
            assert len(final_proofs.records) == len(before_process_use_records)
            for record in final_proofs.records:
                assert [event.event_kind for event in record.events] == [
                    "OBSERVED",
                    "PROVEN_EMPTY",
                ]
            assert (
                resources.invocations.get_invocation_for_attempt(scope, original_attempt.attempt_id)
                == original_invocation
            )
            assert (
                resources.invocations.get_live_actions_for_attempt(
                    scope, original_attempt.attempt_id
                )
                == authorized_entries
            )
            assert [json.loads(line) for line in turn_start_log.read_bytes().splitlines()] == (
                requests_before_stop
            )
            assert len(controller._candidates) == 0
            return
        if crash_after_task_proof:
            assert second_task_key is not None and second_scope is not None
            injection["crash_after_task_proof"] = True
            interrupted = controller.start(retry)
            injection["crash_after_task_proof"] = False
            assert proof_crash_marker.read_bytes() == b"committed"
            assert interrupted.command is not None
            assert interrupted.command.outcome == "PENDING"
            assert interrupted.child_start_exit_code == 86
            interrupted_head = interrupted.inspection.head
            assert interrupted_head is not None and interrupted_head.owner is not None
            assert interrupted_head.owner.state == "RECOVERY_REQUIRED"
            partial_proofs = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
            assert partial_proofs.next_cursor is None
            assert len(partial_proofs.records) == len(before_process_use_records)
            task_proof_records = [
                record
                for record in partial_proofs.records
                if record.intent.process_use_id == old_task_use.intent.process_use_id
            ]
            assert len(task_proof_records) == 1
            assert [event.event_kind for event in task_proof_records[0].events] == [
                "OBSERVED",
                "PROVEN_EMPTY",
            ]
            partial_second_task = resources.tasks.get_task(second_task_key)
            assert partial_second_task is not None
            assert partial_second_task.task.state == "RUNNING"
            partial_second_run = resources.execution.get_run_bundle(second_scope)
            assert partial_second_run is not None
            assert partial_second_run.bundle.steps == ()
            assert partial_second_run.bundle.attempts == ()

            injection["gate_after_proof_append"] = True
            with ThreadPoolExecutor(max_workers=1) as executor:
                recovery_future = executor.submit(controller.start, retry)
                try:
                    gate_deadline = time.monotonic() + 30
                    while not proof_gate_entered.exists() and time.monotonic() < gate_deadline:
                        time.sleep(0.01)
                    assert proof_gate_entered.read_bytes() == b"entered"
                    assert not recovery_future.done()
                    gated_head = resources.control.get_head()
                    assert gated_head.last_generation == 1
                    assert gated_head.owner is not None
                    assert gated_head.owner.state == "RECOVERY_REQUIRED"
                    gated_second_task = resources.tasks.get_task(second_task_key)
                    assert gated_second_task is not None
                    assert gated_second_task.task.state == "RUNNING"
                    gated_second_run = resources.execution.get_run_bundle(second_scope)
                    assert gated_second_run is not None
                    assert gated_second_run.bundle.steps == ()
                    assert gated_second_run.bundle.attempts == ()
                    gated_proofs = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
                    assert gated_proofs.next_cursor is None
                    assert len(gated_proofs.records) == len(before_process_use_records)
                    for record in gated_proofs.records:
                        assert [event.event_kind for event in record.events] == [
                            "OBSERVED",
                            "PROVEN_EMPTY",
                        ]
                finally:
                    proof_gate_release.write_bytes(b"released")
                recovered = recovery_future.result(timeout=60)
            injection["gate_after_proof_append"] = False
        elif include_runnable_task:
            assert second_task_key is not None and second_scope is not None
            injection["gate_recovery_scan"] = True
            with ThreadPoolExecutor(max_workers=1) as executor:
                recovery_future = executor.submit(controller.start, retry)
                try:
                    gate_deadline = time.monotonic() + 30
                    while not recovery_gate_entered.exists() and time.monotonic() < gate_deadline:
                        time.sleep(0.01)
                    assert recovery_gate_entered.read_bytes() == b"entered\n"
                    assert not recovery_future.done()
                    gated_head = resources.control.get_head()
                    assert gated_head.last_generation == 1
                    assert gated_head.owner is not None
                    assert gated_head.owner.identity.generation == 1
                    assert gated_head.owner.state == "RECOVERY_REQUIRED"
                    gated_second_task = resources.tasks.get_task(second_task_key)
                    assert gated_second_task is not None
                    assert gated_second_task.task.state == "RUNNING"
                    assert gated_second_task.current_run == second_scope
                    gated_second_run = resources.execution.get_run_bundle(second_scope)
                    assert gated_second_run is not None
                    assert gated_second_run.bundle.steps == ()
                    assert gated_second_run.bundle.attempts == ()
                    gated_process_uses = resources.invocations.list_process_uses(
                        RUNTIME, 1, limit=16
                    )
                    assert gated_process_uses.records == before_process_use_records
                    gated_requests = [
                        json.loads(line)
                        for line in (
                            profiles_root
                            / "profile.codex"
                            / "codex"
                            / ".agent-harness-offline-turn-start-log"
                        )
                        .read_bytes()
                        .splitlines()
                    ]
                    assert len(gated_requests) == 1
                finally:
                    recovery_gate_release.write_bytes(b"released\n")
                recovered = recovery_future.result(timeout=60)
            injection["gate_recovery_scan"] = False
        else:
            recovered = controller.start(retry)
        if method == "authorized-action":
            recovery_candidates = [
                candidate
                for candidate in controller._candidates
                if candidate.command_id == retry.command_id
            ]
            assert len(recovery_candidates) == 1
            recovery_deadline = time.monotonic() + 45
            while recovered.wait_status == "TIMED_OUT" and time.monotonic() < recovery_deadline:
                assert recovered.command is not None
                assert recovered.command.outcome in ("PENDING", "SUCCEEDED")
                recovered = controller.start(retry)
                assert not recovered.spawned_candidate
                recovery_candidates = [
                    candidate
                    for candidate in controller._candidates
                    if candidate.command_id == retry.command_id
                ]
                assert len(recovery_candidates) == 1
        assert recovered.wait_status == "RESOLVED", (
            recovered.wait_status,
            recovered.command,
            recovered.inspection.head,
            recovered.child_exit_code,
            tuple(
                (candidate.process.pid, candidate.process.poll())
                for candidate in controller._candidates
            ),
        )
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        recovered_owner = recovered.inspection.head.owner if recovered.inspection.head else None
        assert recovered_owner is not None
        assert recovered_owner.identity.generation == 2
        assert recovered_owner.state == "RUNNING"

        proved = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert proved.next_cursor is None
        old_task_after = next(
            record
            for record in proved.records
            if record.intent.process_use_id == old_task_use.intent.process_use_id
        )
        assert [event.event_kind for event in old_task_after.events] == ["OBSERVED", "PROVEN_EMPTY"]
        assert {record.intent.process_use_id for record in proved.records} == {
            record.intent.process_use_id for record in before_process_use_records
        }
        assert all(
            [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
            for record in proved.records
        )
        for record in proved.records:
            proof = json.loads(record.events[-1].event_payload)
            assert proof["process_use_id"] == record.intent.process_use_id
            assert proof["unit_name"] == record.intent.unit_name
        task_proof = json.loads(old_task_after.events[-1].event_payload)
        assert task_proof["process_use_id"] == old_task_use.intent.process_use_id
        assert task_proof["unit_name"] == old_task_use.intent.unit_name
        assert task_proof["unit_observation_after"]["unit_name"] == old_task_use.intent.unit_name
        assert (
            offline_composition._process_status(retained_marker["pid"], old_process_start_time)
            == "ABSENT"
        )
        proof_time = old_task_after.events[-1].recorded_at

        recovered_run = resources.execution.get_run_bundle(scope)
        assert recovered_run is not None
        if request_method == "turn/start":
            unknown_revision_times = []
            for revision in range(1, recovered_run.storage_revision + 1):
                receipt = resources.execution.get_run_revision(scope, revision)
                assert receipt is not None
                historical = next(
                    (
                        item
                        for item in receipt.stored.bundle.attempts
                        if item.attempt_id == original_attempt.attempt_id
                    ),
                    None,
                )
                if historical is not None and historical.outcome == "UNKNOWN":
                    unknown_revision_times.append(receipt.committed_at)
            assert unknown_revision_times
            assert min(unknown_revision_times) >= proof_time

        final_task = resources.tasks.get_task(task_key)
        assert final_task is not None
        # An authorized action with an unknown outcome parks the Task for the user.
        assert final_task.task.state == (
            "RECOVERING" if method == "authorized-action" else "RUNNING"
        )
        assert final_task.closure is None
        assert final_task.review is None
        final_run = resources.execution.get_run_bundle(scope)
        assert final_run is not None
        stored_original = next(
            item
            for item in final_run.bundle.attempts
            if item.attempt_id == original_attempt.attempt_id
        )
        assert (
            sum(
                item.attempt_id == original_attempt.attempt_id for item in final_run.bundle.attempts
            )
            == 1
        )
        if method == "authorized-action":
            assert stored_original.outcome == "UNKNOWN"
            assert stored_original.reconciliation is None
            assert len(final_run.bundle.attempts) == 1
            assert [
                (item.intent.action_id, item.outcome)
                for item in final_run.bundle.actions
                if item.intent.attempt_id == original_attempt.attempt_id
            ] == [(authorized_action_id, "UNKNOWN")]
            assert (
                resources.invocations.get_live_actions_for_attempt(
                    scope, original_attempt.attempt_id
                )
                == authorized_entries
            )
        else:
            assert stored_original.outcome == "FAILED"
        if method == "thread/start":
            assert stored_original.started_at is None
            assert stored_original.reconciliation is None
        elif method in ("turn/start", "unknown-unit"):
            assert stored_original.reconciliation is not None
            assert stored_original.reconciliation.actor_kind == "RUNNER"
            assert stored_original.reconciliation.effects == "UNKNOWN"
        retained_original = resources.invocations.get_invocation_for_attempt(
            scope, original_attempt.attempt_id
        )
        assert retained_original is not None
        assert retained_original.key == original_key
        assert retained_original.plan == original_plan
        if method == "thread/start":
            assert retained_original.phase == "RECEIVED"
            retained_receipt = retained_original.receipt
            assert retained_receipt is not None
            result = retained_receipt.response.exchange.result
            assert result is not None
            assert result.outcome == "FAILED" and result.effects == "NONE"
            assert result.process_terminated is True and result.started_at is None
            assert result.provider_session_ref is None
            assert result.error is not None and result.error.kind == "NOT_STARTED"
            assert result.error.native_code == "NEVER_DISPATCHED"
        else:
            assert retained_original.phase == "DISPATCHED"
            assert retained_original.receipt is None

        final_generation = 2
        if include_runnable_task:
            assert second_task_key is not None and second_scope is not None
            second_deadline = time.monotonic() + 30
            completed_second_task = None
            while time.monotonic() < second_deadline:
                completed_second_task = resources.tasks.get_task(second_task_key)
                if (
                    completed_second_task is not None
                    and completed_second_task.task.state == "WAITING_FOR_APPROVAL"
                ):
                    break
                time.sleep(0.05)
            assert completed_second_task is not None
            assert completed_second_task.task.state == "WAITING_FOR_APPROVAL"
            completed_second_run = resources.execution.get_run_bundle(second_scope)
            assert completed_second_run is not None
            assert len(completed_second_run.bundle.steps) == 1
            assert completed_second_run.bundle.steps[0].state == "COMPLETED"
            assert len(completed_second_run.bundle.attempts) == 1
            second_attempt = completed_second_run.bundle.attempts[0]
            assert second_attempt.outcome == "SUCCEEDED"
            second_invocation = resources.invocations.get_invocation_for_attempt(
                second_scope, second_attempt.attempt_id
            )
            assert second_invocation is not None and second_invocation.receipt is not None
            second_result = second_invocation.receipt.response.exchange.result
            assert second_result is not None and second_result.outcome == "SUCCEEDED"

            turn_start_log = (
                profiles_root / "profile.codex" / "codex" / ".agent-harness-offline-turn-start-log"
            )
            requests_before_restart = [
                json.loads(line) for line in turn_start_log.read_bytes().splitlines()
            ]
            assert len(requests_before_restart) == 2
            assert [item["request"]["method"] for item in requests_before_restart] == [
                "turn/start",
                "turn/start",
            ]
            assert requests_before_restart[0]["pid"] == retained_marker["pid"]
            run_a_before_restart = resources.execution.get_run_bundle(scope)
            assert run_a_before_restart is not None
            proofs_before_restart = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
            assert proofs_before_restart.next_cursor is None

            second_owner_process = controller._candidates[-1].process
            second_owner_process.kill()
            second_owner_process.wait(timeout=10)
            restart_command = _runtime_command(
                "command.authorized-action-multitask.recover-again", "START", 2, seconds=60
            )
            recovered_again = controller.start(restart_command)
            restart_candidates = [
                candidate
                for candidate in controller._candidates
                if candidate.command_id == restart_command.command_id
            ]
            assert len(restart_candidates) == 1
            restart_deadline = time.monotonic() + 45
            while (
                recovered_again.wait_status == "TIMED_OUT" and time.monotonic() < restart_deadline
            ):
                assert recovered_again.command is not None
                assert recovered_again.command.outcome in ("PENDING", "SUCCEEDED")
                recovered_again = controller.start(restart_command)
                assert not recovered_again.spawned_candidate
                restart_candidates = [
                    candidate
                    for candidate in controller._candidates
                    if candidate.command_id == restart_command.command_id
                ]
                assert len(restart_candidates) == 1
            assert recovered_again.wait_status == "RESOLVED"
            assert recovered_again.command is not None
            assert recovered_again.command.outcome == "SUCCEEDED"
            third_owner = (
                recovered_again.inspection.head.owner
                if recovered_again.inspection.head is not None
                else None
            )
            assert third_owner is not None
            assert third_owner.identity.generation == 3
            assert third_owner.state == "RUNNING"

            repeated_task_a = resources.tasks.get_task(task_key)
            assert repeated_task_a is not None and repeated_task_a.task.state == "RECOVERING"
            repeated_run_a = resources.execution.get_run_bundle(scope)
            assert repeated_run_a is not None and len(repeated_run_a.bundle.attempts) == 1
            assert repeated_run_a.bundle.attempts[0] == stored_original
            assert [
                (item.intent.action_id, item.outcome)
                for item in repeated_run_a.bundle.actions
                if item.intent.attempt_id == original_attempt.attempt_id
            ] == [(authorized_action_id, "UNKNOWN")]
            assert (
                resources.invocations.get_live_actions_for_attempt(
                    scope, original_attempt.attempt_id
                )
                == authorized_entries
            )
            assert resources.execution.get_run_bundle(second_scope) == completed_second_run
            assert resources.execution.get_run_bundle(scope) == run_a_before_restart
            assert (
                resources.invocations.get_invocation_for_attempt(
                    second_scope, second_attempt.attempt_id
                )
                == second_invocation
            )
            assert (
                resources.invocations.list_process_uses(RUNTIME, 1, limit=16).records
                == proofs_before_restart.records
            )
            requests_after_restart = [
                json.loads(line) for line in turn_start_log.read_bytes().splitlines()
            ]
            assert requests_after_restart == requests_before_restart
            final_generation = 3

        stopped = controller.stop(
            _runtime_command(
                f"command.{method.replace('/', '-')}-ack-loss.stop",
                "STOP",
                final_generation,
            )
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
        if method == "authorized-action":
            # The provider call is never replayed: one turn/start in total, no second Attempt.
            requests = [
                json.loads(line)
                for line in (
                    profiles_root
                    / "profile.codex"
                    / "codex"
                    / ".agent-harness-offline-turn-start-log"
                )
                .read_bytes()
                .splitlines()
            ]
            assert len(requests) == (2 if include_runnable_task else 1)
            assert all(item["request"]["method"] == "turn/start" for item in requests)
            assert requests[0]["pid"] == retained_marker["pid"]
            parked = resources.tasks.get_task(task_key)
            assert parked is not None and parked.task.state == "RECOVERING"
            assert parked.closure is None and parked.review is None
            parked_run = resources.execution.get_run_bundle(scope)
            assert parked_run is not None and len(parked_run.bundle.attempts) == 1
            assert parked_run.bundle.attempts[0].outcome == "UNKNOWN"
            if include_runnable_task:
                assert second_task_key is not None and second_scope is not None
                second_stored = resources.tasks.get_task(second_task_key)
                assert second_stored is not None
                assert second_stored.task.state == "WAITING_FOR_APPROVAL"
                second_final_run = resources.execution.get_run_bundle(second_scope)
                assert second_final_run is not None
                assert len(second_final_run.bundle.steps) == 1
                assert len(second_final_run.bundle.attempts) == 1
    finally:
        injection["order_identities"] = False
        injection["log_unit_calls"] = False
        injection["gate_recovery_scan"] = False
        injection["pause_task_page_two"] = False
        if include_runnable_task:
            recovery_gate_release.write_bytes(b"released\n")
            proof_gate_release.write_bytes(b"released")
            page_two_release.write_bytes(b"released")
        subprocess.Popen = original_popen  # type: ignore[misc]
        if unknown_process is not None and unknown_process.poll() is None:
            unknown_process.kill()
            unknown_process.wait(timeout=10)
        if frozen_process is not None:
            process_pid, process_start_time = frozen_process
            if offline_composition._process_status(process_pid, process_start_time) == "LIVE":
                offline_composition._signal_exact_process(
                    process_pid, process_start_time, signal.SIGTERM
                )
                cleanup_deadline = time.monotonic() + 2
                while (
                    offline_composition._process_status(process_pid, process_start_time) == "LIVE"
                    and time.monotonic() < cleanup_deadline
                ):
                    time.sleep(0.01)
                if offline_composition._process_status(process_pid, process_start_time) == "LIVE":
                    offline_composition._signal_exact_process(
                        process_pid, process_start_time, signal.SIGKILL
                    )
                    cleanup_deadline = time.monotonic() + 2
                    while (
                        offline_composition._process_status(process_pid, process_start_time)
                        == "LIVE"
                        and time.monotonic() < cleanup_deadline
                    ):
                        time.sleep(0.01)
                if offline_composition._process_status(process_pid, process_start_time) == "LIVE":
                    raise RuntimeError(
                        f"{method} fake AppServer identity remained live after cleanup"
                    )
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


def test_installed_wheel_turn_start_ack_loss_recovers_without_replaying_invocation(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(tmp_path, method="turn/start")


def test_installed_wheel_thread_start_ack_loss_recovers_without_replaying_invocation(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(tmp_path, method="thread/start")


def test_installed_wheel_unknown_inventory_unit_is_never_stopped_and_fences_recovery(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(tmp_path, method="unknown-unit")


def test_installed_wheel_unknown_authorized_action_parks_task_without_replay(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(tmp_path, method="authorized-action")


def test_installed_wheel_recovery_scans_unknown_task_before_dispatching_unrelated_task(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(
        tmp_path, method="authorized-action", include_runnable_task=True
    )


def test_installed_wheel_partial_task_proof_crash_retries_exact_start_without_duplicate_facts(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(
        tmp_path,
        method="authorized-action",
        include_runnable_task=True,
        crash_after_task_proof=True,
    )


def test_installed_wheel_stop_waits_for_partial_page_two_recovery_and_drains_owner(
    tmp_path: Path,
) -> None:
    _exercise_installed_wheel_ack_loss_recovery(
        tmp_path,
        method="authorized-action",
        include_runnable_task=True,
        stop_during_partial_scan=True,
    )


@pytest.mark.parametrize(
    "failure_mode", ("exception", "exit", "preappend_exit", "txn_exit", "final_exit")
)
def test_installed_wheel_recovery_retries_lost_proven_empty_acknowledgement(
    tmp_path: Path,
    failure_mode: Literal["exception", "exit", "preappend_exit", "txn_exit", "final_exit"],
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex)
    provider_digest, _profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    from agent_harness.contracts import GlobalInstructionBundle, ProductTaskResumeRequest
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-lost-proof-ack",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id="snapshot.installed-lost-proof-ack",
        created_at=datetime.now(UTC),
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    marker = tmp_path / "committed-proof-ack-lost.marker"
    launch_marker = tmp_path / "committed-proof-ack-lost.launch"
    original_popen = subprocess.Popen
    injection = {"armed": False}
    recovery_children: list[subprocess.Popen[Any]] = []
    bootstrap = r"""import sys
from pathlib import Path
from contextlib import contextmanager
import agent_harness
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
assert Path(agent_harness.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
marker = Path(sys.argv[1])
failure_mode = sys.argv[2]
original_append = SQLiteProviderInvocationStore.append_process_use_event
original_transaction = SQLiteProviderInvocationStore._transaction
@contextmanager
def crash_before_proof_transaction_commit(self):
    with original_transaction(self) as connection:
        before = connection.execute(
            "SELECT COUNT(*) FROM provider_process_use_events WHERE event_kind = 'PROVEN_EMPTY'"
        ).fetchone()[0]
        yield connection
        after = connection.execute(
            "SELECT COUNT(*) FROM provider_process_use_events WHERE event_kind = 'PROVEN_EMPTY'"
        ).fetchone()[0]
        if failure_mode == "txn_exit" and after > before and not marker.exists():
            row = connection.execute(
                "SELECT process_use_id, sequence, event_kind FROM provider_process_use_events "
                "ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            if row is None or row[2] != "PROVEN_EMPTY" or not connection.in_transaction:
                raise AssertionError("proof row was not visible inside its transaction")
            marker.write_text(
                f"uncommitted:{row[2]}:{row[1]}:{int(connection.in_transaction)}\n",
                encoding="ascii",
            )
            import os
            os._exit(76)
SQLiteProviderInvocationStore._transaction = crash_before_proof_transaction_commit
def lose_first_proof_ack(self, event):
    if event.event_kind == "PROVEN_EMPTY" and failure_mode == "final_exit":
        stored = original_append(self, event)
        if not marker.exists():
            marker.write_text("first-proof-committed\n", encoding="ascii")
            return stored
        marker.write_text("final-proof-committed\n", encoding="ascii")
        import os
        os._exit(75)
    if (
        event.event_kind == "PROVEN_EMPTY"
        and not marker.exists()
        and failure_mode == "preappend_exit"
    ):
        marker.write_text(f"entered:{failure_mode}\n", encoding="ascii")
        import os
        os._exit(72)
    stored = original_append(self, event)
    if event.event_kind == "PROVEN_EMPTY" and not marker.exists():
        marker.write_text(f"committed:{failure_mode}\n", encoding="ascii")
        if failure_mode == "exit":
            import os
            os._exit(73)
        raise RuntimeError("injected lost PROVEN_EMPTY acknowledgement")
    return stored
SQLiteProviderInvocationStore.append_process_use_event = lose_first_proof_ack
sys.argv = ["product_offline_owner_process", *sys.argv[3:]]
from agent_harness.runtime.product_offline_owner_process import main
raise SystemExit(main())
"""

    def wrapped_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        launch_marker.write_text(repr(args), encoding="ascii")
        if (
            injection["armed"]
            and isinstance(args, (list, tuple))
            and len(args) > 3
            and list(args[1:4])
            == ["-I", "-m", "agent_harness.runtime.product_offline_owner_process"]
        ):
            args = [
                sys.executable,
                "-I",
                "-c",
                bootstrap,
                str(marker),
                failure_mode,
                *args[4:],
            ]
        child = original_popen(args, *pargs, **kwargs)
        if injection["armed"] and args[2:3] == ["-c"]:
            recovery_children.append(child)
        return child

    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-lost-proof-ack",
            goal="Complete one local fake Codex Task.",
            acceptance_criteria=("The offline fake Task reaches its normal review state.",),
            snapshot_id="snapshot.installed-lost-proof-ack",
        )
    )
    resume_request = ProductTaskResumeRequest(
        project_id=project_id,
        task_id=task_key.task_id,
        client_request_id="request.installed-lost-proof-ack",
    )
    resources.task_resumes.register(resume_request.canonical_request_json.encode("ascii"))

    def wait_for_review_state(task_id: Any) -> None:
        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_id)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        assert stored is not None and stored.task.state == "WAITING_FOR_APPROVAL"

    def submit_and_wait(task_id: str) -> Any:
        submitted = asyncio.run(
            runner.submit(
                task_id=task_id,
                goal="Complete one local fake Codex Task.",
                acceptance_criteria=("The offline fake Task reaches its normal review state.",),
                snapshot_id="snapshot.installed-lost-proof-ack",
            )
        )
        wait_for_review_state(submitted)
        return submitted

    try:
        first = controller.start(
            _runtime_command("command.installed-lost-proof-ack.start-one", "START", 0)
        )
        assert first.command is not None and first.command.outcome == "SUCCEEDED"
        wait_for_review_state(task_key)
        stopped = controller.stop(
            _runtime_command("command.installed-lost-proof-ack.stop-one", "STOP", 1)
        )
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"

        second = controller.start(
            _runtime_command("command.installed-lost-proof-ack.start-two", "START", 1)
        )
        assert second.command is not None and second.command.outcome == "SUCCEEDED"
        second_owner = second.inspection.head.owner if second.inspection.head is not None else None
        assert second_owner is not None and second_owner.state == "RUNNING"
        assert second_owner.identity.generation == 2
        second_task = submit_and_wait("task.installed-lost-proof-ack.second")
        before_task = resources.tasks.get_task(second_task)
        assert before_task is not None and before_task.task.state == "WAITING_FOR_APPROVAL"
        before_scope = before_task.current_run
        assert before_scope is not None
        before_run = resources.execution.get_run_bundle(before_scope)
        assert before_run is not None
        assert len(before_run.bundle.attempts) == 1
        before_attempt_id = before_run.bundle.attempts[0].attempt_id
        before_invocation = resources.invocations.get_invocation_for_attempt(
            before_scope, before_attempt_id
        )
        assert before_invocation is not None
        second_process = controller._candidates[-1].process
        second_process.terminate()
        assert second_process.wait(timeout=10) is not None

        retry = _runtime_command("command.installed-lost-proof-ack.recover", "START", 2)
        subprocess.Popen = wrapped_popen  # type: ignore[misc, assignment]
        injection["armed"] = True
        interrupted = controller.start(retry)
        assert interrupted.command is not None and interrupted.command.outcome == "PENDING"
        assert interrupted.wait_status == "TIMED_OUT"
        marker_state = (
            "final-proof-committed\n"
            if failure_mode == "final_exit"
            else "uncommitted:PROVEN_EMPTY:2:1\n"
            if failure_mode == "txn_exit"
            else f"entered:{failure_mode}\n"
            if failure_mode == "preappend_exit"
            else f"committed:{failure_mode}\n"
        )
        assert marker.read_text(encoding="ascii") == marker_state, launch_marker.read_text(
            encoding="ascii"
        )
        if failure_mode in ("exit", "preappend_exit", "txn_exit", "final_exit"):
            assert len(recovery_children) == 1
            expected_exit_code = {
                "exit": 73,
                "preappend_exit": 72,
                "txn_exit": 76,
                "final_exit": 75,
            }[failure_mode]
            assert recovery_children[0].wait(timeout=10) == expected_exit_code
        pending = controller.inspect(retry.command_id)
        assert pending.command is not None and pending.command.outcome == "PENDING"
        assert pending.head is not None and pending.head.owner is not None
        assert pending.head.owner.state == "RECOVERY_REQUIRED"
        assert pending.head.owner.identity.generation == 2
        assert pending.process is not None and pending.process.status == "ABSENT"
        assert pending.lock_status == "AVAILABLE"
        if failure_mode in ("final_exit", "txn_exit"):
            assert resources.tasks.get_task(second_task) == before_task
            assert resources.execution.get_run_bundle(before_scope) == before_run
            assert (
                resources.invocations.get_invocation_for_attempt(before_scope, before_attempt_id)
                == before_invocation
            )
        partial = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert partial.next_cursor is None and len(partial.records) == 2
        proof_records = [
            record
            for record in partial.records
            if [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
        ]
        observed_records = [
            record
            for record in partial.records
            if [event.event_kind for event in record.events] == ["OBSERVED"]
        ]
        if failure_mode in ("preappend_exit", "txn_exit"):
            assert len(proof_records) == 0
            assert len(observed_records) == 2
        elif failure_mode == "final_exit":
            assert len(proof_records) == 2
            assert len(observed_records) == 0
        else:
            assert len(proof_records) == 1
            assert len(observed_records) == 1

        recovered = controller.start(retry)
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        retried_launch = launch_marker.read_text(encoding="ascii")
        assert "product_offline_owner_process" in retried_launch
        assert retry.command_id in retried_launch
        assert marker.read_text(encoding="ascii") == marker_state
        third_owner = (
            recovered.inspection.head.owner if recovered.inspection.head is not None else None
        )
        assert third_owner is not None and third_owner.state == "RUNNING"
        assert third_owner.identity.generation == 3
        complete = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert complete.next_cursor is None and len(complete.records) == 2
        assert all(
            [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
            for record in complete.records
        )
        if failure_mode == "final_exit":
            assert complete.records == partial.records
        if failure_mode in ("final_exit", "txn_exit"):
            assert resources.tasks.get_task(second_task) == before_task
            assert resources.execution.get_run_bundle(before_scope) == before_run
            assert (
                resources.invocations.get_invocation_for_attempt(before_scope, before_attempt_id)
                == before_invocation
            )

        final_stop = controller.stop(
            _runtime_command("command.installed-lost-proof-ack.final-stop", "STOP", 3)
        )
        assert final_stop.wait_status == "RESOLVED"
        assert final_stop.command is not None and final_stop.command.outcome == "SUCCEEDED"
        assert final_stop.child_exit_code == 0
        assert final_stop.inspection.lock_status == "AVAILABLE"
    finally:
        subprocess.Popen = original_popen  # type: ignore[misc]
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


@pytest.mark.parametrize(
    "failure_mode",
    (
        "exception",
        "exit_after_delegate",
        "unknown_write_exit",
        "unknown_project_exit",
        "completion_before_claim_exit",
        "intent_only_exit",
    ),
)
def test_installed_wheel_recovery_retries_failed_exact_task_unit_stop(
    tmp_path: Path,
    failure_mode: Literal[
        "exception",
        "exit_after_delegate",
        "unknown_write_exit",
        "unknown_project_exit",
        "completion_before_claim_exit",
        "intent_only_exit",
    ],
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex, wait_for_cancel=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    from agent_harness.contracts import GlobalInstructionBundle, ProductTaskResumeRequest
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.runtime.product_offline_composition import (
        _process_status,
        _signal_exact_process,
    )

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-exact-stop-failure"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-exact-stop-failure",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    profile_home = profiles_root / "profile.codex" / "codex"
    ready_marker = profile_home / ".agent-harness-offline-cancel-ready"
    marker = tmp_path / "failed-exact-task-stop.marker"
    intent_only_marker = tmp_path / "intent-only-unit-created.marker"
    unknown_write_marker = tmp_path / "unknown-attempt-write-not-started.marker"
    unknown_project_marker = tmp_path / "unknown-attempt-projection-not-started.marker"
    claim_marker = tmp_path / "completed-recovery-before-claim.marker"
    original_popen = subprocess.Popen
    injection = {"armed": False, "order_identities": False}
    frozen_process: tuple[int, int] | None = None
    recovery_children: list[subprocess.Popen[Any]] = []
    # The fake subtree observer considers every live unit in the profile. Visit the
    # live Task before the stopped quota unit so recovery reaches the injected stop.
    ordered_identity_bootstrap = r"""import json, sys
from pathlib import Path
from agent_harness.providers.codex import process_use_launch
from agent_harness.providers.codex.launch import unit_name
from agent_harness.providers.codex.process_use import ProcessUseUnitIdentity
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
intent_marker = Path(sys.argv[1])
profiles_root = Path(sys.argv[2])
failure_mode = sys.argv[3]
original_identity = process_use_launch.new_process_use_unit_identity
original_append = SQLiteProviderInvocationStore.append_process_use_event
prefixes = iter(("f", "0"))
def ordered_identity(profile_id):
    original = original_identity(profile_id)
    token = "p" + next(prefixes) + original.launch_token[2:]
    return ProcessUseUnitIdentity(
        process_use_id="codex.process-use." + token,
        launch_token=token,
        unit_name=unit_name(profile_id, token) + ".scope",
    )
process_use_launch.new_process_use_unit_identity = ordered_identity
def exit_before_observed_ack(self, event):
    retained = self.get_process_use(event.process_use_id)
    if (
        failure_mode == "intent_only_exit"
        and event.event_kind == "OBSERVED"
        and retained is not None
        and json.loads(retained.intent.intent_payload).get("purpose") == "TASK_ATTEMPT"
        and not intent_marker.exists()
    ):
        intent = json.loads(retained.intent.intent_payload)
        state_path = (
            profiles_root / intent["profile_id"] / ".offline-process-use"
            / f"{intent['unit_name']}.json"
        )
        state = json.loads(state_path.read_text(encoding="ascii"))
        if (
            state["process_use_id"] != event.process_use_id
            or state["unit_name"] != intent["unit_name"]
            or state["status"] != "RUNNING"
        ):
            raise AssertionError("fake unit state differs from the retained intent")
        intent_marker.write_text(json.dumps({"intent": intent, "state": state}), encoding="ascii")
        import os
        os._exit(80)
    return original_append(self, event)
SQLiteProviderInvocationStore.append_process_use_event = exit_before_observed_ack
sys.argv = ["product_offline_owner_process", *sys.argv[4:]]
from agent_harness.runtime.product_offline_owner_process import main
raise SystemExit(main())
"""
    bootstrap = r"""import json, signal, sys
from pathlib import Path
import agent_harness
from agent_harness.core.product_runner import ProductRunner
from agent_harness.providers.codex.process_use import TaskAttemptProcessUseIntentV2
from agent_harness.runtime import product_recovery, product_startup
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_offline_composition import (
    ProductOfflineComposition,
    _process_status,
    _signal_exact_process,
)
assert Path(agent_harness.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
marker = Path(sys.argv[1])
unknown_write_marker = Path(sys.argv[2])
target_task_id = sys.argv[3]
target_attempt_id = sys.argv[4]
failure_mode = sys.argv[5]
unknown_project_marker = Path(sys.argv[6])
claim_marker = Path(sys.argv[7])
original_stop = ProductOfflineComposition.stop_exact_unit
original_observe = ProductOfflineComposition.observe_exact_unit
async def record_stopped_observation(self, intent, parent, capsule, anchor):
    result = await original_observe(self, intent, parent, capsule, anchor)
    if (
        type(intent) is TaskAttemptProcessUseIntentV2
        and result.status == "PRESENT_STOPPED"
        and marker.exists()
    ):
        retained = json.loads(marker.read_text(encoding="ascii"))
        retained["stopped_observations"] = retained.get("stopped_observations", 0) + 1
        marker.write_text(json.dumps(retained), encoding="ascii")
    return result
ProductOfflineComposition.observe_exact_unit = record_stopped_observation
async def fail_first_task_stop(self, intent, parent, capsule, anchor, guard, previous):
    if type(intent) is TaskAttemptProcessUseIntentV2:
        record = self._read_record(intent, capsule)
        if record is None:
            raise RuntimeError("fake TaskAttempt process-use identity disappeared")
        current = {
            "intent_id": intent.process_use_id,
            "unit_name": intent.unit_name,
            "pid": record["pid"],
            "start_time_ticks": record["start_time_ticks"],
            "stop_calls": 0,
            "delegate_completed": False,
            "stopped_observations": 0,
        }
        if marker.exists():
            current.update(json.loads(marker.read_text(encoding="ascii")))
            if (
                current["intent_id"] != intent.process_use_id
                or current["unit_name"] != intent.unit_name
                or current["pid"] != record["pid"]
                or current["start_time_ticks"] != record["start_time_ticks"]
            ):
                raise RuntimeError("retry selected a different TaskAttempt process-use identity")
        current["stop_calls"] += 1
        marker.write_text(json.dumps(current), encoding="ascii")
        if failure_mode == "exception" and current["stop_calls"] == 1:
            raise RuntimeError("injected exact TaskAttempt process-use stop failure")
        if _process_status(record["pid"], record["start_time_ticks"]) == "LIVE":
            _signal_exact_process(record["pid"], record["start_time_ticks"], signal.SIGCONT)
        result = await original_stop(self, intent, parent, capsule, anchor, guard, previous)
        if _process_status(record["pid"], record["start_time_ticks"]) != "ABSENT":
            raise RuntimeError(
                "delegated TaskAttempt unit stop did not make the exact process absent"
            )
        if failure_mode == "exit_after_delegate" and not current["delegate_completed"]:
            current["delegate_completed"] = True
            marker.write_text(json.dumps(current), encoding="ascii")
            import os
            os._exit(74)
        current["delegate_completed"] = True
        marker.write_text(json.dumps(current), encoding="ascii")
        return result
    return await original_stop(self, intent, parent, capsule, anchor, guard, previous)
ProductOfflineComposition.stop_exact_unit = fail_first_task_stop
original_write_bundle = ProductRunner._write_bundle
async def exit_before_unknown_attempt_write(self, scope, expected_revision, target):
    matching = [
        attempt for attempt in target.attempts if attempt.attempt_id == target_attempt_id
    ]
    if (
        failure_mode == "unknown_write_exit"
        and scope.task_id == target_task_id
        and len(matching) == 1
        and matching[0].outcome == "UNKNOWN"
        and not unknown_write_marker.exists()
    ):
        unknown_write_marker.write_text(
            json.dumps({
                "task_id": scope.task_id,
                "run_id": scope.run_id,
                "attempt_id": matching[0].attempt_id,
                "outcome": matching[0].outcome,
                "expected_revision": expected_revision,
            }),
            encoding="ascii",
        )
        import os
        os._exit(76)
    return await original_write_bundle(self, scope, expected_revision, target)
ProductRunner._write_bundle = exit_before_unknown_attempt_write
original_project = ProductRunner._project
async def exit_before_unknown_attempt_projection(self, scope, attempt_id, decision):
    if (
        failure_mode == "unknown_project_exit"
        and scope.task_id == target_task_id
        and attempt_id == target_attempt_id
        and not unknown_project_marker.exists()
    ):
        stored = await self._bundle(scope)
        matching = [
            attempt for attempt in stored.bundle.attempts if attempt.attempt_id == target_attempt_id
        ]
        if len(matching) == 1 and matching[0].outcome == "UNKNOWN":
            unknown_project_marker.write_text(
                json.dumps({
                    "task_id": scope.task_id,
                    "run_id": scope.run_id,
                    "attempt_id": matching[0].attempt_id,
                    "outcome": matching[0].outcome,
                }),
                encoding="ascii",
            )
            import os
            os._exit(78)
    return await original_project(self, scope, attempt_id, decision)
ProductRunner._project = exit_before_unknown_attempt_projection
target_start_command_id = sys.argv[8]
original_observe_process = product_recovery.observe_process
original_scan_projects = product_recovery._scan_projects
original_recover_profile_process_uses = product_recovery.recover_profile_process_uses
original_validate_for_root = LocalOwnerLock.validate_for_root
original_apply_claim = product_startup._apply_claim
def claim_state():
    if not claim_marker.exists():
        return None
    return json.loads(claim_marker.read_text(encoding="ascii"))
def save_claim_state(value):
    claim_marker.write_text(json.dumps(value), encoding="ascii")
def record_retry_event(name, **facts):
    state = claim_state()
    if state is None:
        return
    state.setdefault("retry_events", []).append({"name": name, **facts})
    save_claim_state(state)
def observe_old_process(identity):
    result = original_observe_process(identity)
    state = claim_state()
    if (
        state is not None
        and identity.model_dump(mode="json") == state["old_process"]
    ):
        record_retry_event("old_process_observed", status=result.status)
    return result
product_recovery.observe_process = observe_old_process
async def recover_profile_uses_again(*args, **kwargs):
    result = await original_recover_profile_process_uses(*args, **kwargs)
    record_retry_event(
        "process_use_proofs_revalidated",
        profile_id=args[2],
        recovered_process_use_ids=list(result.recovered_process_use_ids),
        already_proven_empty_ids=list(result.already_proven_empty_ids),
    )
    return result
product_recovery.recover_profile_process_uses = recover_profile_uses_again
async def scan_recovery_projects(*args, **kwargs):
    result = await original_scan_projects(*args, **kwargs)
    record_retry_event("continuity_scan", status=result.status)
    return result
product_recovery._scan_projects = scan_recovery_projects
def validate_held_owner_lock(self, expected_root, expected_identity):
    result = original_validate_for_root(self, expected_root, expected_identity)
    record_retry_event(
        "held_owner_lock_validated",
        held=self._root_fd is not None and self._lock_fd is not None,
    )
    return result
LocalOwnerLock.validate_for_root = validate_held_owner_lock
def gate_completed_recovery_claim(*args, **kwargs):
    if failure_mode not in ("completion_before_claim_exit", "intent_only_exit"):
        return original_apply_claim(*args, **kwargs)
    resources, owner_lock, owner_identity, process_identity, command_id = args[:5]
    head = resources.control.get_head()
    command = resources.control.get_command(command_id)
    if not claim_marker.exists():
        assert command_id == target_start_command_id
        assert command is not None and command.outcome == "PENDING"
        assert head.recovery_only is True
        assert head.owner is not None and head.owner.state == "FAILED"
        assert head.owner.identity.generation == 2
        assert head.last_generation == 2
        claim_marker.write_text(
            json.dumps({
                "command_id": command_id,
                "command_outcome": command.outcome,
                "old_generation": head.last_generation,
                "old_owner_state": head.owner.state,
                "recovery_only": head.recovery_only,
                "old_process": head.owner.process.model_dump(mode="json"),
                "retry_events": [],
            }),
            encoding="ascii",
        )
        import os
        os._exit(79)
    assert command_id == target_start_command_id
    state = claim_state()
    assert state is not None
    events = state.get("retry_events", [])
    observation_indexes = [
        index
        for index, event in enumerate(events)
        if event.get("name") == "old_process_observed"
        and event.get("status") in ("ABSENT", "DIFFERENT_IDENTITY")
    ]
    scan_indexes = [
        index
        for index, event in enumerate(events)
        if event.get("name") == "continuity_scan"
        and event.get("status") in ("READY", "SAFELY_PARKED")
    ]
    proof_indexes = [
        index
        for index, event in enumerate(events)
        if event.get("name") == "process_use_proofs_revalidated"
        and event.get("already_proven_empty_ids")
        and not event.get("recovered_process_use_ids")
    ]
    assert observation_indexes and scan_indexes and proof_indexes
    assert scan_indexes[0] > observation_indexes[0]
    assert proof_indexes[0] < scan_indexes[0]
    assert any(
        event.get("name") == "held_owner_lock_validated"
        and event.get("held") is True
        for event in events[scan_indexes[0] + 1 :]
    )
    state["claim_delegated"] = True
    save_claim_state(state)
    return original_apply_claim(*args, **kwargs)
product_startup._apply_claim = gate_completed_recovery_claim
sys.argv = ["product_offline_owner_process", *sys.argv[9:]]
from agent_harness.runtime.product_offline_owner_process import main
raise SystemExit(main())
"""
    bootstrap = bootstrap.replace("__FAILURE_MODE__", repr(failure_mode))

    def wrapped_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if (
            (injection["armed"] or injection["order_identities"])
            and isinstance(args, (list, tuple))
            and len(args) > 3
            and list(args[1:4])
            == ["-I", "-m", "agent_harness.runtime.product_offline_owner_process"]
        ):
            if injection["order_identities"]:
                args = [
                    sys.executable,
                    "-I",
                    "-c",
                    ordered_identity_bootstrap,
                    str(intent_only_marker),
                    str(profiles_root),
                    failure_mode,
                    *args[4:],
                ]
            else:
                args = [
                    sys.executable,
                    "-I",
                    "-c",
                    bootstrap,
                    str(marker),
                    str(unknown_write_marker),
                    task_key.task_id,
                    attempt_id,
                    failure_mode,
                    str(unknown_project_marker),
                    str(claim_marker),
                    retry.command_id,
                    *args[4:],
                ]
        child = original_popen(args, *pargs, **kwargs)
        if injection["armed"] and args[2:3] == ["-c"]:
            recovery_children.append(child)
        return child

    try:
        first = controller.start(
            _runtime_command("command.installed-exact-stop-failure.start-one", "START", 0)
        )
        assert first.command is not None and first.command.outcome == "SUCCEEDED"
        stopped = controller.stop(
            _runtime_command("command.installed-exact-stop-failure.stop-one", "STOP", 1)
        )
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0

        task_key = asyncio.run(
            runner.submit(
                task_id="task.installed-exact-stop-failure",
                goal="Wait for the owner to be interrupted during the fake Codex turn.",
                acceptance_criteria=("The fixed fake turn remains active for recovery.",),
                snapshot_id=snapshot_id,
            )
        )
        resume_request = ProductTaskResumeRequest(
            project_id=project_id,
            task_id=task_key.task_id,
            client_request_id="request.installed-exact-stop-failure",
        )
        resources.task_resumes.register(resume_request.canonical_request_json.encode("ascii"))
        ready_marker.unlink(missing_ok=True)
        assert not ready_marker.exists()

        subprocess.Popen = wrapped_popen  # type: ignore[misc, assignment]
        injection["order_identities"] = True
        second = controller.start(
            _runtime_command("command.installed-exact-stop-failure.start-two", "START", 1)
        )
        injection["order_identities"] = False
        assert second.command is not None and second.command.outcome == "SUCCEEDED"
        second_owner = second.inspection.head.owner if second.inspection.head is not None else None
        assert second_owner is not None and second_owner.identity.generation == 2
        assert second_owner.execution_basis == "CODEX_PROCESS_BOUND_V1"

        deadline = time.monotonic() + 15
        if failure_mode == "intent_only_exit":
            while time.monotonic() < deadline and not intent_only_marker.exists():
                time.sleep(0.05)
            assert intent_only_marker.exists()
            second_process = controller._candidates[-1].process
            assert second_process.wait(timeout=10) == 80
        else:
            while time.monotonic() < deadline:
                try:
                    if ready_marker.read_bytes() == b"ready\n":
                        break
                except FileNotFoundError:
                    pass
                time.sleep(0.05)
            assert ready_marker.read_bytes() == b"ready\n"
        before_task = resources.tasks.get_task(task_key)
        assert before_task is not None and before_task.task.state == "RUNNING"
        scope = before_task.current_run
        assert scope is not None
        before_run = resources.execution.get_run_bundle(scope)
        assert before_run is not None
        assert len(before_run.bundle.attempts) == 1
        attempt_id = before_run.bundle.attempts[0].attempt_id
        before_invocation = resources.invocations.get_invocation_for_attempt(scope, attempt_id)
        assert before_invocation is not None
        assert before_invocation.plan.actions == ()
        assert resources.invocations.get_live_actions_for_attempt(scope, attempt_id) == ()
        before_page = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert before_page.next_cursor is None
        assert [
            json.loads(record.intent.intent_payload)["purpose"] for record in before_page.records
        ] == ["TASK_ATTEMPT", "QUOTA_OBSERVATION"]
        task_uses = [
            record
            for record in before_page.records
            if json.loads(record.intent.intent_payload).get("purpose") == "TASK_ATTEMPT"
        ]
        assert len(task_uses) == 1
        task_use = task_uses[0]
        if failure_mode == "intent_only_exit":
            assert task_use.events == ()
            crash_marker = json.loads(intent_only_marker.read_text(encoding="ascii"))
            assert crash_marker["intent"]["process_use_id"] == task_use.intent.process_use_id
            assert crash_marker["intent"]["unit_name"] == task_use.intent.unit_name
            assert crash_marker["state"]["process_use_id"] == task_use.intent.process_use_id
            assert crash_marker["state"]["unit_name"] == task_use.intent.unit_name
            assert crash_marker["state"]["status"] == "RUNNING"
        else:
            assert [event.event_kind for event in task_use.events] == ["OBSERVED"]
        use_state = (
            profiles_root
            / "profile.codex"
            / ".offline-process-use"
            / f"{task_use.intent.unit_name}.json"
        )
        active_state = json.loads(use_state.read_text(encoding="ascii"))
        assert active_state["status"] == "RUNNING"
        frozen_process = (active_state["pid"], active_state["start_time_ticks"])
        assert _process_status(*frozen_process) == "LIVE"
        if failure_mode == "intent_only_exit":
            assert crash_marker["state"]["pid"] == frozen_process[0]
            assert crash_marker["state"]["start_time_ticks"] == frozen_process[1]
            assert crash_marker["state"]["capsule_digest"] == task_use.intent.capsule_digest
            known_units = {record.intent.unit_name for record in before_page.records}
            inventoried_units = {
                path.name.removesuffix(".json")
                for path in (profiles_root / "profile.codex" / ".offline-process-use").glob(
                    "*.json"
                )
            }
            assert inventoried_units == known_units
        _signal_exact_process(*frozen_process, signal.SIGSTOP)
        assert _process_status(*frozen_process) == "LIVE"

        second_process = controller._candidates[-1].process
        if failure_mode != "intent_only_exit":
            second_process.kill()
            assert second_process.wait(timeout=10) is not None
        assert _process_status(*frozen_process) == "LIVE"

        retry = _runtime_command("command.installed-exact-stop-failure.recover", "START", 2)
        crash_task = resources.tasks.get_task(task_key)
        crash_run = resources.execution.get_run_bundle(scope)
        crash_invocation = resources.invocations.get_invocation_for_attempt(scope, attempt_id)
        assert crash_task == before_task
        assert crash_run == before_run
        assert crash_invocation == before_invocation
        injection["armed"] = True
        failed = controller.start(retry)
        assert failed.command is not None and failed.command.outcome == "PENDING"
        assert failed.wait_status != "RESOLVED"
        assert len(recovery_children) == 1
        recovery_child = recovery_children[0]
        recovery_child_exit_code = recovery_child.wait(timeout=10)
        assert marker.exists()
        marker_value = json.loads(marker.read_text(encoding="ascii"))
        assert marker_value["intent_id"] == task_use.intent.process_use_id
        assert marker_value["unit_name"] == task_use.intent.unit_name
        assert marker_value["pid"] == frozen_process[0]
        assert marker_value["start_time_ticks"] == frozen_process[1]
        if failure_mode == "intent_only_exit":
            assert recovery_child_exit_code == 79
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is True
            claim_state_value = json.loads(claim_marker.read_text(encoding="ascii"))
            assert claim_state_value["command_id"] == retry.command_id
            assert claim_state_value["command_outcome"] == "PENDING"
            assert claim_state_value["old_generation"] == 2
            assert claim_state_value["recovery_only"] is True
        elif failure_mode == "exit_after_delegate":
            assert recovery_child_exit_code == 74
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is True
        elif failure_mode == "unknown_write_exit":
            assert recovery_child_exit_code == 76
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is True
            write_value = json.loads(unknown_write_marker.read_text(encoding="ascii"))
            assert write_value["task_id"] == task_key.task_id
            assert write_value["run_id"] == scope.run_id
            assert write_value["attempt_id"] == attempt_id
            assert write_value["outcome"] == "UNKNOWN"
        elif failure_mode == "unknown_project_exit":
            assert recovery_child_exit_code == 78
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is True
            project_value = json.loads(unknown_project_marker.read_text(encoding="ascii"))
            assert project_value["task_id"] == task_key.task_id
            assert project_value["run_id"] == scope.run_id
            assert project_value["attempt_id"] == attempt_id
            assert project_value["outcome"] == "UNKNOWN"
        elif failure_mode in ("completion_before_claim_exit", "intent_only_exit"):
            assert recovery_child_exit_code == 79
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is True
            claim_state_value = json.loads(claim_marker.read_text(encoding="ascii"))
            assert claim_state_value["command_id"] == retry.command_id
            assert claim_state_value["command_outcome"] == "PENDING"
            assert claim_state_value["old_generation"] == 2
            assert claim_state_value["old_owner_state"] == "FAILED"
            assert claim_state_value["recovery_only"] is True
        else:
            assert marker_value["stop_calls"] == 1
            assert marker_value["delegate_completed"] is False
        pending = controller.inspect(retry.command_id)
        assert pending.command is not None and pending.command.outcome == "PENDING"
        assert pending.head is not None and pending.head.owner is not None
        assert pending.head.owner.state == (
            "FAILED"
            if failure_mode in ("completion_before_claim_exit", "intent_only_exit")
            else "RECOVERY_REQUIRED"
        )
        assert pending.head.owner.identity.generation == 2
        assert pending.head.recovery_only is True
        assert pending.head.last_generation == 2
        assert pending.process is not None and pending.process.status == "ABSENT"
        assert pending.lock_status == "AVAILABLE"
        failed_page = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        if failure_mode in (
            "unknown_write_exit",
            "unknown_project_exit",
            "completion_before_claim_exit",
            "intent_only_exit",
        ):
            assert failed_page.next_cursor is None
            assert len(failed_page.records) == 2
            assert all(
                [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
                for record in failed_page.records
                if record.intent.process_use_id != task_use.intent.process_use_id
            )
        else:
            assert all(
                [event.event_kind for event in record.events] == ["OBSERVED"]
                for record in failed_page.records
            )
        failed_task_use = next(
            record
            for record in failed_page.records
            if record.intent.process_use_id == task_use.intent.process_use_id
        )
        assert [event.event_kind for event in failed_task_use.events] == (
            ["PROVEN_EMPTY"]
            if failure_mode == "intent_only_exit"
            else ["OBSERVED", "PROVEN_EMPTY"]
            if failure_mode
            in ("unknown_write_exit", "unknown_project_exit", "completion_before_claim_exit")
            else ["OBSERVED"]
        )
        if failure_mode == "intent_only_exit":
            proof_payload = json.loads(failed_task_use.events[0].event_payload)
            assert proof_payload["transition"] == "INTENT_TO_PROVEN_EMPTY"
            assert proof_payload["process_use_id"] == task_use.intent.process_use_id
            assert proof_payload["unit_name"] == task_use.intent.unit_name
            assert marker_value["stopped_observations"] >= 1
        assert _process_status(*frozen_process) == (
            "ABSENT"
            if failure_mode
            in (
                "exit_after_delegate",
                "unknown_write_exit",
                "unknown_project_exit",
                "completion_before_claim_exit",
                "intent_only_exit",
            )
            else "LIVE"
        )
        if failure_mode != "completion_before_claim_exit":
            assert resources.tasks.get_task(task_key) == before_task
        failed_run = resources.execution.get_run_bundle(scope)
        if failure_mode == "unknown_project_exit":
            assert failed_run is not None
            failed_attempt = next(
                attempt
                for attempt in failed_run.bundle.attempts
                if attempt.attempt_id == attempt_id
            )
            assert failed_attempt.outcome == "UNKNOWN"
            assert failed_attempt.reconciliation is None
        elif failure_mode in ("completion_before_claim_exit", "intent_only_exit"):
            assert failed_run is not None
            failed_attempt = next(
                attempt
                for attempt in failed_run.bundle.attempts
                if attempt.attempt_id == attempt_id
            )
            assert failed_attempt.outcome == "FAILED"
            if failure_mode == "intent_only_exit":
                assert failed_attempt.reconciliation is None
            else:
                assert failed_attempt.reconciliation is not None
                assert failed_attempt.reconciliation.actor_kind == "RUNNER"
                assert failed_attempt.reconciliation.effects == "UNKNOWN"
                assert failed_attempt.reconciliation.workspace_commit_id
                completed_reconciliation = failed_attempt.reconciliation
        elif failure_mode != "intent_only_exit":
            assert failed_run == before_run
        if failure_mode == "intent_only_exit":
            failed_invocation = resources.invocations.get_invocation_for_attempt(scope, attempt_id)
            assert failed_invocation is not None
            assert failed_invocation.key == before_invocation.key
            assert failed_invocation.plan == before_invocation.plan
        elif failure_mode != "completion_before_claim_exit":
            assert (
                resources.invocations.get_invocation_for_attempt(scope, attempt_id)
                == before_invocation
            )

        before_final_task = resources.tasks.get_task(task_key)
        before_final_invocation = resources.invocations.get_invocation_for_attempt(
            scope, attempt_id
        )
        recovered = controller.start(retry)
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        if failure_mode == "intent_only_exit":
            assert resources.tasks.get_task(task_key) == before_final_task
            assert resources.execution.get_run_bundle(scope) == failed_run
            assert (
                resources.invocations.get_invocation_for_attempt(scope, attempt_id)
                == before_final_invocation
            )
        assert marker.exists()
        recovered_marker = json.loads(marker.read_text(encoding="ascii"))
        if failure_mode == "exit_after_delegate":
            assert recovered_marker["stop_calls"] == 1
            assert recovered_marker["delegate_completed"] is True
            assert recovered_marker["stopped_observations"] >= 1
        elif failure_mode == "unknown_write_exit":
            assert recovered_marker["stop_calls"] == 1
            assert recovered_marker["delegate_completed"] is True
        elif failure_mode == "unknown_project_exit":
            assert recovered_marker["stop_calls"] == 1
            assert recovered_marker["delegate_completed"] is True
        elif failure_mode in ("completion_before_claim_exit", "intent_only_exit"):
            assert recovered_marker["stop_calls"] == 1
            assert recovered_marker["delegate_completed"] is True
            claim_state_value = json.loads(claim_marker.read_text(encoding="ascii"))
            retry_events = claim_state_value["retry_events"]
            event_names = [event["name"] for event in retry_events]
            assert "old_process_observed" in event_names
            assert "continuity_scan" in event_names
            assert "held_owner_lock_validated" in event_names
            assert claim_state_value["claim_delegated"] is True
            observed = next(
                event for event in retry_events if event["name"] == "old_process_observed"
            )
            assert observed["status"] in ("ABSENT", "DIFFERENT_IDENTITY")
            proof_revalidation = next(
                event for event in retry_events if event["name"] == "process_use_proofs_revalidated"
            )
            assert proof_revalidation["recovered_process_use_ids"] == []
            assert set(proof_revalidation["already_proven_empty_ids"]) == {
                record.intent.process_use_id for record in failed_page.records
            }
        else:
            assert recovered_marker["stop_calls"] == 2
            assert recovered_marker["delegate_completed"] is True
        third_owner = (
            recovered.inspection.head.owner if recovered.inspection.head is not None else None
        )
        assert third_owner is not None and third_owner.state == "RUNNING"
        assert third_owner.identity.generation == 3
        complete = resources.invocations.list_process_uses(RUNTIME, 2, limit=16)
        assert complete.next_cursor is None
        if failure_mode == "intent_only_exit":
            complete_event_kinds = sorted(
                [event.event_kind for event in record.events] for record in complete.records
            )
            assert complete_event_kinds == [
                ["OBSERVED", "PROVEN_EMPTY"],
                ["PROVEN_EMPTY"],
            ]
            assert complete.records == failed_page.records
            assert {record.intent.process_use_id for record in complete.records} == {
                record.intent.process_use_id for record in before_page.records
            }
        else:
            assert all(
                [event.event_kind for event in record.events] == ["OBSERVED", "PROVEN_EMPTY"]
                for record in complete.records
            )
        recovered_task_use = next(
            record
            for record in complete.records
            if record.intent.process_use_id == task_use.intent.process_use_id
        )
        assert [event.event_kind for event in recovered_task_use.events] == (
            ["PROVEN_EMPTY"] if failure_mode == "intent_only_exit" else ["OBSERVED", "PROVEN_EMPTY"]
        )
        assert _process_status(*frozen_process) == "ABSENT"
        if failure_mode in (
            "unknown_write_exit",
            "unknown_project_exit",
            "completion_before_claim_exit",
        ):
            assert complete.records == failed_page.records
            final_bundle = resources.execution.get_run_bundle(scope)
            assert final_bundle is not None
            original_attempt = next(
                attempt
                for attempt in final_bundle.bundle.attempts
                if attempt.attempt_id == attempt_id
            )
            assert original_attempt.outcome == "FAILED"
            assert original_attempt.reconciliation is not None
            assert original_attempt.reconciliation.actor_kind == "RUNNER"
            assert original_attempt.reconciliation.effects == "UNKNOWN"
            assert original_attempt.reconciliation.workspace_commit_id
            if failure_mode == "completion_before_claim_exit":
                assert original_attempt.reconciliation == completed_reconciliation
            final_invocation = resources.invocations.get_invocation_for_attempt(scope, attempt_id)
            assert final_invocation is not None
            assert final_invocation.key == before_invocation.key

        final_stop = controller.stop(
            _runtime_command("command.installed-exact-stop-failure.final-stop", "STOP", 3)
        )
        assert final_stop.wait_status == "RESOLVED"
        assert final_stop.command is not None and final_stop.command.outcome == "SUCCEEDED"
        assert final_stop.child_exit_code == 0
        assert final_stop.inspection.lock_status == "AVAILABLE"
    finally:
        subprocess.Popen = original_popen  # type: ignore[misc]
        ready_marker.unlink(missing_ok=True)
        if frozen_process is not None:
            try:
                if _process_status(*frozen_process) == "LIVE":
                    _signal_exact_process(*frozen_process, signal.SIGCONT)
                    _signal_exact_process(*frozen_process, signal.SIGTERM)
                    cleanup_deadline = time.monotonic() + 2
                    while (
                        _process_status(*frozen_process) == "LIVE"
                        and time.monotonic() < cleanup_deadline
                    ):
                        time.sleep(0.02)
                    if _process_status(*frozen_process) == "LIVE":
                        _signal_exact_process(*frozen_process, signal.SIGKILL)
            except RuntimeError:
                pass
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


@pytest.mark.parametrize("shared_account", (False, True))
def test_installed_wheel_product_owner_switches_codex_profiles_after_quota_checkpoint(
    tmp_path: Path, shared_account: bool
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    import hashlib

    from agent_harness.contracts import AccountProfile, AgentDefinition, GlobalInstructionBundle
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.core.workspaces import workspace_ref
    from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile
    from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-profile-switch-codex"
    prepare_fake_app_server(fake_codex, profile_switch_test=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    primary_account = "offline-profile.codex"
    secondary_account = "offline-profile.codex.secondary"
    primary_hash = hashlib.sha256(primary_account.encode("ascii")).hexdigest()
    secondary_hash = (
        primary_hash
        if shared_account
        else hashlib.sha256(secondary_account.encode("ascii")).hexdigest()
    )
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    primary = catalog.get_profile("profile.codex")
    assert primary is not None
    catalog.put_profile(
        primary.model_copy(update={"settings_revision": 2, "account_id_sha256": primary_hash}),
        expected_settings_revision=1,
    )
    secondary_profile_id = "profile.codex.secondary"
    secondary_root = profiles_root / secondary_profile_id
    secondary_root.mkdir(mode=0o700)
    (secondary_root / "codex").mkdir(mode=0o700)
    (secondary_root / "home").mkdir(mode=0o700)
    lock_path = secondary_root / "profile.lock"
    lock_path.touch(mode=0o600)
    lock_path.chmod(0o600)
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=AccountProfile(
                profile_id=secondary_profile_id,
                revision=1,
                name="Secondary Codex test profile",
                provider_id="provider.codex",
            ),
            profiles_root_ref=str(profiles_root),
            enabled=True,
            account_id_sha256=secondary_hash,
        ),
        expected_settings_revision=None,
    )
    primary_record = catalog.get_profile("profile.codex")
    secondary_record = catalog.get_profile(secondary_profile_id)
    assert primary_record is not None and secondary_record is not None
    assert primary_record.account_id_sha256 == primary_hash
    assert secondary_record.account_id_sha256 == secondary_hash
    assert (
        primary_record.account_id_sha256 == secondary_record.account_id_sha256
    ) is shared_account
    seed_eligible(profiles_root, "profile.codex")
    seed_eligible(profiles_root, secondary_profile_id)
    secondary_agent_id = "agent.codex.secondary"
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id=secondary_agent_id,
                revision=1,
                name="Secondary Codex test agent",
                role_id=fixture_role_id,
                role_revision=1,
                provider_id="provider.codex",
                profile_id=secondary_profile_id,
                priority=0,
            ),
            status="PRODUCT",
        ),
        None,
    )

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-profile-switch"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", secondary_agent_id),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-profile-switch",
            revision=1,
            text="Continue from the retained checkpoint across the two fake account buckets.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    project = resources.configuration.get_latest_project(project_id)
    assert project is not None
    resources.configuration.save_project_revision(
        project.model_copy(
            update={
                "config_revision": project.config_revision + 1,
                "enabled_agent_ids": (
                    "agent.fake",
                    "agent.codex",
                    secondary_agent_id,
                ),
            }
        ),
        project.config_revision,
    )
    from agent_harness.core.product_runner import ProductRunner

    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-profile-switch",
            goal="Create a result after the primary fake account reaches its quota.",
            acceptance_criteria=("The secondary account completes from the safe checkpoint.",),
            snapshot_id=snapshot_id,
        )
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        start_command = _runtime_command(
            "command.installed-profile-switch.start", "START", 0, seconds=60
        )
        started = controller.start(start_command)
        if started.wait_status == "TIMED_OUT":
            expected_registered_command = start_command.model_copy(
                update={"execution_basis": "CODEX_PROCESS_BOUND_V1"}
            )
            pending = resources.control.get_command(start_command.command_id)
            assert pending is not None and pending.outcome in ("PENDING", "SUCCEEDED")
            assert pending.command == expected_registered_command
            inspection = controller.inspect(start_command.command_id)
            assert inspection.status == "KNOWN"
            assert inspection.command is not None
            assert inspection.command.command == expected_registered_command
            assert inspection.command.outcome in ("PENDING", "SUCCEEDED")
            assert inspection.head is not None
            if inspection.head.owner is not None:
                assert inspection.head.owner.state in ("STARTING", "RUNNING")
                assert inspection.head.start_command is not None
                assert inspection.head.start_command.command == expected_registered_command
            candidates = [
                candidate
                for candidate in controller._candidates
                if candidate.command_id == start_command.command_id
            ]
            assert len(candidates) == 1
            initial_candidate = candidates[0].process
            assert initial_candidate.poll() is None

            start_deadline = time.monotonic() + 45
            while started.wait_status == "TIMED_OUT" and time.monotonic() < start_deadline:
                assert any(
                    candidate.command_id == start_command.command_id
                    and candidate.process is initial_candidate
                    for candidate in controller._candidates
                )
                started = controller.start(start_command)
                assert not started.spawned_candidate
                assert any(
                    candidate.command_id == start_command.command_id
                    and candidate.process is initial_candidate
                    for candidate in controller._candidates
                )
                assert initial_candidate.poll() is None
                if started.wait_status == "TIMED_OUT":
                    pending = resources.control.get_command(start_command.command_id)
                    assert pending is not None
                    assert pending.command == expected_registered_command
                    inspection = controller.inspect(start_command.command_id)
                    assert inspection.status == "KNOWN"
                    assert inspection.command is not None
                    assert inspection.command.command == expected_registered_command
                    assert inspection.command.outcome in ("PENDING", "SUCCEEDED")
                    assert inspection.head is not None
                    if inspection.head.owner is not None:
                        assert inspection.head.owner.state in ("STARTING", "RUNNING")
                        assert inspection.head.start_command is not None
                        assert inspection.head.start_command.command == expected_registered_command
            assert started.wait_status != "TIMED_OUT", (
                "the identical START command did not resolve before its bounded retry deadline"
            )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        command_page = resources.control.list_commands(limit=64)
        assert command_page.next_cursor is None
        assert {item.record.command.command_id for item in command_page.records} == {
            start_command.command_id
        }
        candidates = [
            candidate
            for candidate in controller._candidates
            if candidate.command_id == start_command.command_id
        ]
        assert len(candidates) == 1

        deadline = time.monotonic() + 90
        stored = None
        terminal_states = (
            (
                "WAITING_FOR_QUOTA",
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            )
            if shared_account
            else ("WAITING_FOR_APPROVAL", "COMPLETED", "FAILED", "CANCELLED")
        )
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in terminal_states:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the installed owner did not finish the fake profile-switch Task")

        assert stored is not None
        assert stored.task.state == (
            "WAITING_FOR_QUOTA" if shared_account else "WAITING_FOR_APPROVAL"
        )
        from agent_harness.contracts import RunScope

        scope = RunScope(project_id=project_id, task_id=task_key.task_id, run_id="run.1")
        run_record = resources.execution.get_run_bundle(scope)
        assert run_record is not None
        bundle = run_record.bundle
        assert [(step.agent_id, step.state, step.end_reason) for step in bundle.steps] == (
            [("agent.codex", "RUNNING", None)]
            if shared_account
            else [
                ("agent.codex", "FAILED", "QUOTA"),
                (secondary_agent_id, "COMPLETED", None),
            ]
        )
        assert [
            (attempt.agent_id, attempt.profile_id, attempt.outcome) for attempt in bundle.attempts
        ] == (
            [("agent.codex", "profile.codex", "FAILED")]
            if shared_account
            else [
                ("agent.codex", "profile.codex", "FAILED"),
                (secondary_agent_id, secondary_profile_id, "SUCCEEDED"),
            ]
        )
        first = resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1")
        assert first is not None
        assert first.plan.request.profile_id == "profile.codex"
        if shared_account:
            assert first.phase == "RECEIVED"
            assert first.receipt is not None
            result = first.receipt.response.exchange.result
            assert result is not None and result.outcome == "FAILED"
            assert result.error is not None and result.error.kind == "VERIFIED_QUOTA"
        second = resources.invocations.get_invocation_for_attempt(scope, "attempt.2.1")
        assert (second is None) is shared_account
        if not shared_account:
            assert second is not None
            assert second.plan.request.profile_id == secondary_profile_id
        assert resources.invocations.get_provider_session_ref(scope, "attempt.1.1") == (
            "thr-profile.codex"
        )
        workspace = resources.workspace_managers[0].resolve(workspace_ref(task_key.task_id))
        assert (workspace / "checkpoint.txt").read_text(encoding="ascii") == (
            "checkpoint before quota switch\n"
        )
        if shared_account:
            assert not (workspace / "result.txt").exists()
            from agent_harness.core.product_runner_waits import QuotaWaitRegistry

            wait = QuotaWaitRegistry(resources.paths.runner_quota_waits).get(
                project_id, task_key.task_id
            )
            assert wait is not None
            assert wait.next_check_at > datetime.now(UTC)
        else:
            assert second is not None
            assert resources.invocations.get_provider_session_ref(scope, "attempt.2.1") == (
                f"thr-{secondary_profile_id}"
            )
            assert "Diff against the base:" in second.plan.request.instructions
            assert "+checkpoint before quota switch" in second.plan.request.instructions
            assert "Created a safe checkpoint before quota." in second.plan.request.instructions
            assert (workspace / "result.txt").read_text(encoding="ascii") == (
                "completed after profile switch\n"
            )

        stopped = controller.stop(
            _runtime_command("command.installed-profile-switch.stop", "STOP", 1)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


@pytest.mark.parametrize(
    ("restart_after_wait", "wait_intervention"),
    (
        (False, "none"),
        (True, "none"),
        (False, "profile-disabled"),
        (False, "role-revoked"),
        (False, "profile-drift"),
        (False, "wait-index-lost"),
        (False, "quota-observation-error"),
        (False, "quota-observation-unknown"),
        (False, "future-reset-hint"),
        (False, "cancel-requested"),
    ),
    ids=(
        "same-generation",
        "owner-restart",
        "profile-revoked",
        "role-revoked",
        "profile-drift",
        "wait-index-lost",
        "quota-observation-error",
        "quota-observation-unknown",
        "future-reset-hint",
        "cancel-requested",
    ),
)
def test_installed_wheel_product_owner_rechecks_due_quota_wait_before_codex_dispatch(
    tmp_path: Path,
    restart_after_wait: bool,
    wait_intervention: Literal[
        "none",
        "profile-disabled",
        "role-revoked",
        "profile-drift",
        "wait-index-lost",
        "quota-observation-error",
        "quota-observation-unknown",
        "future-reset-hint",
        "cancel-requested",
    ],
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    import hashlib

    from agent_harness.contracts import (
        GlobalInstructionBundle,
        ProductTaskCancellationRequest,
        RunScope,
    )
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_runner_waits import (
        QuotaObservationRetryRegistry,
        QuotaWait,
        QuotaWaitRegistry,
    )
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.core.workspaces import workspace_ref
    from agent_harness.state.product_task_cancellations import StoredProductTaskCancellation
    from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-quota-wait-codex"
    prepare_fake_app_server(fake_codex, quota_wait_test=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )
    seed_eligible(profiles_root, "profile.codex")

    account_id = "offline-profile.codex"
    account_hash = hashlib.sha256(account_id.encode("ascii")).hexdigest()
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    primary = catalog.get_profile("profile.codex")
    assert primary is not None
    catalog.put_profile(
        primary.model_copy(update={"settings_revision": 2, "account_id_sha256": account_hash}),
        expected_settings_revision=1,
    )
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-quota-wait"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-quota-wait",
            revision=1,
            text="Wait for a fresh quota check before continuing this Codex Task.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    project = resources.configuration.get_latest_project(project_id)
    assert project is not None
    resources.configuration.save_project_revision(
        project.model_copy(
            update={
                "config_revision": project.config_revision + 1,
                "enabled_agent_ids": ("agent.fake", "agent.codex"),
            }
        ),
        project.config_revision,
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-quota-wait",
            goal="Wait until the Codex account reports fresh availability.",
            acceptance_criteria=("The owner dispatches only after the fresh quota observation.",),
            snapshot_id=snapshot_id,
        )
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        start_command = _runtime_command(
            "command.installed-quota-wait.start", "START", 0, seconds=60
        )
        started = controller.start(start_command)
        if started.wait_status == "TIMED_OUT":
            candidates = [
                candidate
                for candidate in controller._candidates
                if candidate.command_id == start_command.command_id
            ]
            assert len(candidates) == 1
            initial_candidate = candidates[0].process
            assert initial_candidate.poll() is None
            start_deadline = time.monotonic() + 45
            while started.wait_status == "TIMED_OUT" and time.monotonic() < start_deadline:
                started = controller.start(start_command)
                assert not started.spawned_candidate
                candidates = [
                    candidate
                    for candidate in controller._candidates
                    if candidate.command_id == start_command.command_id
                ]
                assert len(candidates) == 1
                assert candidates[0].process is initial_candidate
                if started.wait_status == "TIMED_OUT":
                    assert initial_candidate.poll() is None
            assert started.wait_status != "TIMED_OUT", (
                "the identical START command did not resolve before its bounded retry deadline"
            )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"

        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_QUOTA",
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        else:
            pytest.fail("the installed owner did not record a quota wait")
        assert stored is not None and stored.task.state == "WAITING_FOR_QUOTA"
        scope = RunScope(project_id=project_id, task_id=task_key.task_id, run_id="run.1")
        before = resources.execution.get_run_bundle(scope)
        assert before is not None
        assert before.bundle.steps == () and before.bundle.attempts == ()
        assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None

        waits = QuotaWaitRegistry(resources.paths.runner_quota_waits)
        wait = waits.get(project_id, task_key.task_id)
        assert wait is not None and wait.next_check_at > datetime.now(UTC)
        profile_home = profiles_root / "profile.codex" / "codex"
        observed = profile_home / ".agent-harness-offline-quota-observed"
        stop_generation = 1
        if restart_after_wait:
            first_process = controller._candidates[-1].process
            assert first_process.poll() is None
            first_process.terminate()
            assert first_process.wait(timeout=10) is not None
            first_head = resources.control.get_head()
            assert first_head.owner is not None
            assert first_head.owner.identity.generation == 1
            assert first_head.owner.state == "RUNNING"
            assert controller.inspect().lock_status == "AVAILABLE"

            recover_command = _runtime_command(
                "command.installed-quota-wait.recover", "START", 1, seconds=60
            )
            recovered = controller.start(recover_command)
            if recovered.wait_status == "TIMED_OUT":
                candidates = [
                    candidate
                    for candidate in controller._candidates
                    if candidate.command_id == recover_command.command_id
                ]
                assert len(candidates) == 1
                recovery_candidate = candidates[0].process
                assert recovery_candidate.poll() is None
                recovery_deadline = time.monotonic() + 45
                while recovered.wait_status == "TIMED_OUT" and time.monotonic() < recovery_deadline:
                    recovered = controller.start(recover_command)
                    assert not recovered.spawned_candidate
                    candidates = [
                        candidate
                        for candidate in controller._candidates
                        if candidate.command_id == recover_command.command_id
                    ]
                    assert len(candidates) == 1
                    assert candidates[0].process is recovery_candidate
                    if recovered.wait_status == "TIMED_OUT":
                        assert recovery_candidate.poll() is None
                assert recovered.wait_status != "TIMED_OUT", (
                    "the identical recovery START did not resolve before its bounded retry deadline"
                )
            assert recovered.wait_status == "RESOLVED"
            assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
            assert recovered.inspection.head is not None
            recovered_owner = recovered.inspection.head.owner
            assert recovered_owner is not None
            assert recovered_owner.identity.generation == 2
            assert recovered_owner.state == "RUNNING"
            still_waiting = resources.tasks.get_task(task_key)
            assert still_waiting is not None and still_waiting.task.state == "WAITING_FOR_QUOTA"
            still_wait = waits.get(project_id, task_key.task_id)
            assert still_wait is not None and still_wait.next_check_at > datetime.now(UTC)
            still_wait_bundle = resources.execution.get_run_bundle(scope)
            assert still_wait_bundle is not None
            assert still_wait_bundle.bundle.steps == () and still_wait_bundle.bundle.attempts == ()
            assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
            stop_generation = 2
            assert not observed.exists()

        release = profile_home / ".agent-harness-offline-quota-released"
        if wait_intervention == "profile-disabled":
            current_profile = catalog.get_profile("profile.codex")
            assert current_profile is not None and current_profile.enabled
            catalog.put_profile(
                current_profile.model_copy(
                    update={
                        "settings_revision": current_profile.settings_revision + 1,
                        "enabled": False,
                    }
                ),
                expected_settings_revision=current_profile.settings_revision,
            )
        elif wait_intervention == "role-revoked":
            current_role = catalog.get_role(fixture_role_id, 1)
            assert current_role is not None and current_role.approval is not None
            catalog.revoke_role_approval(
                fixture_role_id,
                1,
                actor="user.owner",
                at=datetime.now(UTC),
                expected_events=current_role.approval_event_count,
            )
        elif wait_intervention == "profile-drift":
            current_profile = catalog.get_profile("profile.codex")
            assert current_profile is not None and current_profile.enabled
            catalog.put_profile(
                current_profile.model_copy(
                    update={
                        "settings_revision": current_profile.settings_revision + 1,
                        "profile": current_profile.profile.model_copy(
                            update={
                                "revision": current_profile.profile.revision + 1,
                                "name": "Changed profile after quota wait",
                            }
                        ),
                    }
                ),
                expected_settings_revision=current_profile.settings_revision,
            )
        elif wait_intervention in {
            "quota-observation-error",
            "quota-observation-unknown",
        }:
            observation_marker = profile_home / (
                ".agent-harness-offline-quota-error"
                if wait_intervention == "quota-observation-error"
                else ".agent-harness-offline-quota-unknown"
            )
            descriptor = os.open(
                observation_marker,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(
                    b"error\n" if wait_intervention == "quota-observation-error" else b"unknown\n"
                )
                stream.flush()
                os.fsync(stream.fileno())
        elif wait_intervention in {"none", "wait-index-lost"}:
            descriptor = os.open(
                release,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(b"released\n")
                stream.flush()
                os.fsync(stream.fileno())
        candidate_changed = wait_intervention in {
            "profile-disabled",
            "role-revoked",
            "profile-drift",
        }
        process_uses_before_due = None
        if candidate_changed or wait_intervention in {
            "quota-observation-error",
            "quota-observation-unknown",
            "future-reset-hint",
            "cancel-requested",
        }:
            process_uses_before_due = resources.invocations.list_process_uses(
                RUNTIME, stop_generation, limit=16
            )
            assert process_uses_before_due.next_cursor is None
            process_use_ids_before_due = tuple(
                record.intent.process_use_id for record in process_uses_before_due.records
            )
            process_use_count_before_due = len(process_uses_before_due.records)
        if wait_intervention == "wait-index-lost":
            waits.remove(project_id, task_key.task_id)
            assert waits.get(project_id, task_key.task_id) is None
        else:
            reset_hint = (
                datetime.now(UTC) + timedelta(hours=1)
                if wait_intervention == "future-reset-hint"
                else wait.reset_hint
            )
            due_wait = QuotaWait(
                project_id=project_id,
                task_id=task_key.task_id,
                reset_hint=reset_hint,
                next_check_at=datetime.now(UTC) - timedelta(seconds=1),
                observed_at=wait.observed_at,
                unknown_count=wait.unknown_count,
            )
            if wait_intervention == "cancel-requested":
                request = ProductTaskCancellationRequest(
                    project_id=project_id,
                    task_id=task_key.task_id,
                    client_request_id="request.installed-quota-wait-cancel",
                )

                async def make_due_and_queue_cancel() -> StoredProductTaskCancellation:
                    with runner._lock(task_key):
                        waits.record(due_wait)
                        return resources.task_cancellations.register(
                            request.canonical_request_json.encode("ascii")
                        )

                queued_cancellation = asyncio.run(make_due_and_queue_cancel())
                assert queued_cancellation.request == request
                assert queued_cancellation.receipt.request_status == "REQUESTED"
            else:
                waits.record(due_wait)

        if wait_intervention == "cancel-requested":
            assert process_uses_before_due is not None
            queued = resources.task_cancellations.get_by_identity(
                project_id, task_key.task_id, "request.installed-quota-wait-cancel"
            )
            assert queued is not None and queued.request == request
            deadline = time.monotonic() + 30
            cancelled = None
            while time.monotonic() < deadline:
                cancelled = resources.tasks.get_task(task_key)
                if cancelled is not None and cancelled.task.state in (
                    "COMPLETED",
                    "FAILED",
                    "CANCELLED",
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("the owner did not deliver cancellation for the quota-waiting Task")
            assert cancelled is not None and cancelled.task.state == "CANCELLED"
            assert cancelled.closure is not None
            after = resources.execution.get_run_bundle(scope)
            assert after is not None
            assert after.bundle.run.state == "CANCELLED"
            assert cancelled.current_run == scope
            assert after.bundle.steps == before.bundle.steps == ()
            assert after.bundle.attempts == before.bundle.attempts == ()
            assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
            assert waits.get(project_id, task_key.task_id) is None
            process_uses_after_cancel = resources.invocations.list_process_uses(
                RUNTIME, stop_generation, limit=16
            )
            assert process_uses_after_cancel.next_cursor is None
            assert len(process_uses_after_cancel.records) == process_use_count_before_due
            assert (
                tuple(record.intent.process_use_id for record in process_uses_after_cancel.records)
                == process_use_ids_before_due
            )
            assert process_uses_after_cancel.records == process_uses_before_due.records
            assert asyncio.run(runner.due_quota_waits(datetime.now(UTC))).task_keys == ()

            stopped = controller.stop(
                _runtime_command("command.installed-quota-wait.stop", "STOP", stop_generation)
            )
            assert stopped.wait_status == "RESOLVED"
            assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
            assert stopped.child_exit_code == 0
            assert stopped.inspection.lock_status == "AVAILABLE"
            return

        if wait_intervention in {
            "quota-observation-error",
            "quota-observation-unknown",
        }:
            assert process_uses_before_due is not None
            retries = QuotaObservationRetryRegistry(
                resources.paths.runner_quota_observation_retries
            )
            deadline = time.monotonic() + 30
            retry = None
            while time.monotonic() < deadline:
                retry = retries.get(project_id, task_key.task_id)
                if retry is not None:
                    break
                time.sleep(0.05)
            else:
                pytest.fail("the owner did not record a failed quota observation retry")
            assert retry is not None
            assert retry.failure_count == 1
            assert retry.next_retry_at > datetime.now(UTC)
            still_waiting = resources.tasks.get_task(task_key)
            assert still_waiting is not None and still_waiting.task.state == "WAITING_FOR_QUOTA"
            after = resources.execution.get_run_bundle(scope)
            assert after is not None
            assert after.bundle.steps == () and after.bundle.attempts == ()
            assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
            assert observation_marker.exists()
            assert not observed.exists()
            assert not release.exists()
            process_uses_after_error = resources.invocations.list_process_uses(
                RUNTIME, stop_generation, limit=16
            )
            assert process_uses_after_error.next_cursor is None
            assert len(process_uses_after_error.records) == len(process_uses_before_due.records) + 1
            previous_ids = {
                record.intent.process_use_id for record in process_uses_before_due.records
            }
            new_records = tuple(
                record
                for record in process_uses_after_error.records
                if record.intent.process_use_id not in previous_ids
            )
            assert len(new_records) == 1
            quota_intent = json.loads(new_records[0].intent.intent_payload)
            assert quota_intent["purpose"] == "QUOTA_OBSERVATION"
            due_page = asyncio.run(runner.due_quota_waits(datetime.now(UTC)))
            assert due_page.task_keys == ()

            stopped = controller.stop(
                _runtime_command("command.installed-quota-wait.stop", "STOP", stop_generation)
            )
            assert stopped.wait_status == "RESOLVED"
            assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
            assert stopped.child_exit_code == 0
            assert stopped.inspection.lock_status == "AVAILABLE"
            return

        if wait_intervention == "future-reset-hint":
            assert process_uses_before_due is not None
            deadline = time.monotonic() + 30
            refreshed_wait = None
            while time.monotonic() < deadline:
                refreshed_wait = waits.get(project_id, task_key.task_id)
                if (
                    refreshed_wait is not None
                    and refreshed_wait.reset_hint is None
                    and refreshed_wait.next_check_at > datetime.now(UTC)
                    and refreshed_wait.unknown_count > wait.unknown_count
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("the owner did not replace a stale reset hint after fresh exhaustion")
            assert refreshed_wait is not None and refreshed_wait.reset_hint is None
            still_waiting = resources.tasks.get_task(task_key)
            assert still_waiting is not None and still_waiting.task.state == "WAITING_FOR_QUOTA"
            after = resources.execution.get_run_bundle(scope)
            assert after is not None
            assert after.bundle.steps == () and after.bundle.attempts == ()
            assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
            assert not observed.exists()
            assert not release.exists()
            process_uses_after_hint = resources.invocations.list_process_uses(
                RUNTIME, stop_generation, limit=16
            )
            assert process_uses_after_hint.next_cursor is None
            assert len(process_uses_after_hint.records) == len(process_uses_before_due.records) + 1
            previous_ids = {
                record.intent.process_use_id for record in process_uses_before_due.records
            }
            new_records = tuple(
                record
                for record in process_uses_after_hint.records
                if record.intent.process_use_id not in previous_ids
            )
            assert len(new_records) == 1
            quota_intent = json.loads(new_records[0].intent.intent_payload)
            assert quota_intent["purpose"] == "QUOTA_OBSERVATION"
            due_page = asyncio.run(runner.due_quota_waits(datetime.now(UTC)))
            assert due_page.task_keys == ()

            stopped = controller.stop(
                _runtime_command("command.installed-quota-wait.stop", "STOP", stop_generation)
            )
            assert stopped.wait_status == "RESOLVED"
            assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
            assert stopped.child_exit_code == 0
            assert stopped.inspection.lock_status == "AVAILABLE"
            return

        if candidate_changed:
            assert process_uses_before_due is not None
            deadline = time.monotonic() + 30
            refreshed_wait = None
            while time.monotonic() < deadline:
                refreshed_wait = waits.get(project_id, task_key.task_id)
                if (
                    refreshed_wait is not None
                    and refreshed_wait.next_check_at > datetime.now(UTC)
                    and refreshed_wait.unknown_count > wait.unknown_count
                ):
                    break
                time.sleep(0.05)
            else:
                pytest.fail("the owner did not refresh the wait after profile revocation")
            assert refreshed_wait is not None
            still_waiting = resources.tasks.get_task(task_key)
            assert still_waiting is not None and still_waiting.task.state == "WAITING_FOR_QUOTA"
            after = resources.execution.get_run_bundle(scope)
            assert after is not None
            assert after.bundle.steps == () and after.bundle.attempts == ()
            assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
            assert not observed.exists()
            assert not release.exists()
            process_uses_after_wait = resources.invocations.list_process_uses(
                RUNTIME, stop_generation, limit=16
            )
            assert process_uses_after_wait.next_cursor is None
            assert len(process_uses_after_wait.records) == process_use_count_before_due
            assert (
                tuple(record.intent.process_use_id for record in process_uses_after_wait.records)
                == process_use_ids_before_due
            )
            assert process_uses_after_wait.records == process_uses_before_due.records

            stopped = controller.stop(
                _runtime_command("command.installed-quota-wait.stop", "STOP", stop_generation)
            )
            assert stopped.wait_status == "RESOLVED"
            assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
            assert stopped.child_exit_code == 0
            assert stopped.inspection.lock_status == "AVAILABLE"
            return

        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        else:
            pytest.fail("the owner did not dispatch after the due fresh quota observation")
        assert stored is not None and stored.task.state == "WAITING_FOR_APPROVAL"
        after = resources.execution.get_run_bundle(scope)
        assert after is not None
        assert [(step.agent_id, step.state, step.end_reason) for step in after.bundle.steps] == [
            ("agent.codex", "COMPLETED", None)
        ]
        assert [
            (attempt.agent_id, attempt.profile_id, attempt.outcome)
            for attempt in after.bundle.attempts
        ] == [("agent.codex", "profile.codex", "SUCCEEDED")]
        invocation = resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None
        assert invocation.plan.request.profile_id == "profile.codex"
        assert resources.invocations.get_provider_session_ref(scope, "attempt.1.1") == (
            "thr-profile.codex"
        )
        assert observed.read_bytes() == b"available\n"
        workspace = resources.workspace_managers[0].resolve(workspace_ref(task_key.task_id))
        assert (workspace / "result.txt").read_text(encoding="ascii") == (
            "completed after quota wait\n"
        )

        stopped = controller.stop(
            _runtime_command("command.installed-quota-wait.stop", "STOP", stop_generation)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


def test_installed_wheel_product_owner_restarts_wait_then_selects_available_account(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    from agent_harness.contracts import (
        AccountProfile,
        AgentDefinition,
        GlobalInstructionBundle,
        RunScope,
    )
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_runner_waits import QuotaWait, QuotaWaitRegistry
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.core.workspaces import workspace_ref
    from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile
    from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    support_binary.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-restart-profile-failover-codex"
    prepare_fake_app_server(fake_codex, quota_wait_test=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    primary_account = "offline-profile.codex"
    secondary_account = "offline-profile.codex.secondary"
    primary_hash = hashlib.sha256(primary_account.encode("ascii")).hexdigest()
    secondary_hash = hashlib.sha256(secondary_account.encode("ascii")).hexdigest()
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    primary = catalog.get_profile("profile.codex")
    assert primary is not None
    catalog.put_profile(
        primary.model_copy(update={"settings_revision": 2, "account_id_sha256": primary_hash}),
        expected_settings_revision=1,
    )
    secondary_profile_id = "profile.codex.secondary"
    secondary_root = profiles_root / secondary_profile_id
    secondary_root.mkdir(mode=0o700)
    (secondary_root / "codex").mkdir(mode=0o700)
    (secondary_root / "home").mkdir(mode=0o700)
    lock_path = secondary_root / "profile.lock"
    lock_path.touch(mode=0o600)
    lock_path.chmod(0o600)
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=AccountProfile(
                profile_id=secondary_profile_id,
                revision=1,
                name="Secondary Codex failover test profile",
                provider_id="provider.codex",
            ),
            profiles_root_ref=str(profiles_root),
            enabled=True,
            account_id_sha256=secondary_hash,
        ),
        expected_settings_revision=None,
    )
    seed_eligible(profiles_root, "profile.codex")
    seed_eligible(profiles_root, secondary_profile_id)
    assert primary_hash != secondary_hash
    secondary_agent_id = "agent.codex.secondary"
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id=secondary_agent_id,
                revision=1,
                name="Secondary Codex failover test agent",
                role_id=fixture_role_id,
                role_revision=1,
                provider_id="provider.codex",
                profile_id=secondary_profile_id,
                priority=0,
            ),
            status="PRODUCT",
        ),
        None,
    )

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-restart-profile-failover"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", secondary_agent_id),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-restart-profile-failover",
            revision=1,
            text="Wait for a fresh quota check before selecting an available account.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    project = resources.configuration.get_latest_project(project_id)
    assert project is not None
    resources.configuration.save_project_revision(
        project.model_copy(
            update={
                "config_revision": project.config_revision + 1,
                "enabled_agent_ids": ("agent.fake", "agent.codex", secondary_agent_id),
            }
        ),
        project.config_revision,
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-restart-profile-failover",
            goal="Wait for the second distinct account to become available after owner restart.",
            acceptance_criteria=("Dispatch once after fresh availability is observed.",),
            snapshot_id=snapshot_id,
        )
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        started = controller.start(
            _runtime_command(
                "command.installed-restart-profile-failover.start", "START", 0, seconds=60
            )
        )
        start_owner = started.inspection.head.owner if started.inspection.head is not None else None
        first_candidate = controller._candidates[-1] if controller._candidates else None
        child_proc = (
            Path("/proc") / str(first_candidate.process.pid)
            if first_candidate is not None
            else None
        )
        child_status = (
            (child_proc / "status").read_text(encoding="ascii")
            if child_proc is not None and (child_proc / "status").is_file()
            else ""
        )
        child_state = next(
            (
                line.partition(":")[2].strip()
                for line in child_status.splitlines()
                if line.startswith("State:")
            ),
            None,
        )
        child_wchan = (
            (child_proc / "wchan").read_text(encoding="ascii").strip()
            if child_proc is not None and (child_proc / "wchan").is_file()
            else None
        )
        assert started.wait_status == "RESOLVED", (
            f"wait={started.wait_status}, spawned={started.spawned_candidate}, "
            f"child_exit={started.child_exit_code}, "
            f"child_start_exit={started.child_start_exit_code}, "
            f"child_log={started.child_log_path is not None}, "
            f"child_pid={first_candidate.process.pid if first_candidate is not None else None}, "
            f"child_state={child_state}, child_wchan={child_wchan}, "
            f"inspection={started.inspection.status}, lock={started.inspection.lock_status}, "
            f"owner={start_owner.state if start_owner is not None else None}, "
            f"command={started.command.outcome if started.command is not None else None}"
        )
        assert started.command is not None and started.command.outcome == "SUCCEEDED"

        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state == "WAITING_FOR_QUOTA":
                break
            time.sleep(0.05)
        else:
            pytest.fail("the installed owner did not record the distinct-account quota wait")
        assert stored is not None and stored.task.state == "WAITING_FOR_QUOTA"
        original_created_at = stored.task.created_at
        scope = RunScope(project_id=project_id, task_id=task_key.task_id, run_id="run.1")
        before = resources.execution.get_run_bundle(scope)
        assert before is not None
        assert before.bundle.steps == () and before.bundle.attempts == ()
        assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
        waits = QuotaWaitRegistry(resources.paths.runner_quota_waits)
        wait = waits.get(project_id, task_key.task_id)
        assert wait is not None and wait.next_check_at > datetime.now(UTC)

        for profile_id in ("profile.codex", secondary_profile_id):
            profile_home = profiles_root / profile_id / "codex"
            assert not (profile_home / ".agent-harness-offline-quota-released").exists()
            assert not (profile_home / ".agent-harness-offline-quota-observed").exists()

        first_process = controller._candidates[-1].process
        assert first_process.poll() is None
        first_process.terminate()
        assert first_process.wait(timeout=10) is not None
        first_head = resources.control.get_head()
        assert first_head.owner is not None
        assert first_head.owner.identity.generation == 1
        assert first_head.owner.state == "RUNNING"
        assert controller.inspect().lock_status == "AVAILABLE"

        recovered = controller.start(
            _runtime_command("command.installed-restart-profile-failover.recover", "START", 1)
        )
        assert recovered.wait_status == "RESOLVED"
        assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
        assert recovered.inspection.head is not None
        recovered_owner = recovered.inspection.head.owner
        assert recovered_owner is not None
        assert recovered_owner.identity.generation == 2
        assert recovered_owner.state == "RUNNING"
        still_waiting = resources.tasks.get_task(task_key)
        assert still_waiting is not None
        assert still_waiting.task.task_id == task_key.task_id
        assert still_waiting.task.state == "WAITING_FOR_QUOTA"
        assert still_waiting.task.created_at == original_created_at
        still_wait = waits.get(project_id, task_key.task_id)
        assert still_wait is not None and still_wait.next_check_at > datetime.now(UTC)
        still_wait_bundle = resources.execution.get_run_bundle(scope)
        assert still_wait_bundle is not None
        assert still_wait_bundle.bundle.steps == () and still_wait_bundle.bundle.attempts == ()
        assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
        for profile_id in ("profile.codex", secondary_profile_id):
            profile_home = profiles_root / profile_id / "codex"
            assert not (profile_home / ".agent-harness-offline-quota-released").exists()
            assert not (profile_home / ".agent-harness-offline-quota-observed").exists()

        secondary_home = profiles_root / secondary_profile_id / "codex"
        release = secondary_home / ".agent-harness-offline-quota-released"
        descriptor = os.open(
            release,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(b"released\n")
            stream.flush()
            os.fsync(stream.fileno())
        waits.record(
            QuotaWait(
                project_id=project_id,
                task_id=task_key.task_id,
                reset_hint=wait.reset_hint,
                next_check_at=datetime.now(UTC) - timedelta(seconds=1),
                observed_at=wait.observed_at,
                unknown_count=wait.unknown_count,
            )
        )

        deadline = time.monotonic() + 30
        stored = None
        while time.monotonic() < deadline:
            stored = resources.tasks.get_task(task_key)
            if stored is not None and stored.task.state in (
                "WAITING_FOR_APPROVAL",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        else:
            pytest.fail("the restarted owner did not dispatch after fresh quota availability")
        assert stored is not None and stored.task.state == "WAITING_FOR_APPROVAL"
        assert stored.task.task_id == task_key.task_id
        assert stored.task.created_at == original_created_at
        after = resources.execution.get_run_bundle(scope)
        assert after is not None
        assert [(step.agent_id, step.state, step.end_reason) for step in after.bundle.steps] == [
            (secondary_agent_id, "COMPLETED", None)
        ]
        assert [
            (attempt.agent_id, attempt.profile_id, attempt.outcome)
            for attempt in after.bundle.attempts
        ] == [(secondary_agent_id, secondary_profile_id, "SUCCEEDED")]
        invocation = resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None
        assert invocation.plan.request.profile_id == secondary_profile_id
        assert resources.invocations.get_provider_session_ref(scope, "attempt.1.1") == (
            f"thr-{secondary_profile_id}"
        )
        assert (
            secondary_home / ".agent-harness-offline-quota-observed"
        ).read_bytes() == b"available\n"
        primary_home = profiles_root / "profile.codex" / "codex"
        assert not (primary_home / ".agent-harness-offline-quota-observed").exists()
        assert (secondary_home / ".agent-harness-offline-quota-released").read_bytes() == (
            b"released\n"
        )
        workspace = resources.workspace_managers[0].resolve(workspace_ref(task_key.task_id))
        assert (workspace / "result.txt").read_text(encoding="ascii") == (
            "completed after quota wait\n"
        )

        stopped = controller.stop(
            _runtime_command("command.installed-restart-profile-failover.stop", "STOP", 2)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
    finally:
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


def test_installed_wheel_product_owner_interrupts_and_drains_active_task_cancellation(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed-wheel interpreter")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    try:
        writer, reader = socket.socketpair()
    except PermissionError:
        pytest.skip("the managed sandbox blocks local socketpair creation")
    try:
        writer.send(b"x")
        assert reader.recv(1) == b"x"
    except PermissionError:
        pytest.skip("the managed sandbox blocks the asyncio socketpair wakeup")
    finally:
        writer.close()
        reader.close()

    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    LocalOwnerLock(root).acquire().close()
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex, wait_for_cancel=True)
    provider_digest, profiles_root = _configure_codex_capsule(
        root,
        role_id=fixture_role_id,
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
    )

    from agent_harness.contracts import (
        GlobalInstructionBundle,
        ProductTaskCancellationRequest,
    )
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-active-cancellation"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.fake"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.installed-active-cancellation",
            revision=1,
            text="Run only the local fixed fake AppServer fixture.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    runner = next(
        binding.runner for binding in resources.bindings if binding.project_id == project_id
    )
    assert isinstance(runner, ProductRunner)
    profile_home = profiles_root / "profile.codex" / "codex"
    ready_marker = profile_home / ".agent-harness-offline-cancel-ready"
    interrupt_marker = profile_home / ".agent-harness-offline-cancel-interrupted"
    task_key = asyncio.run(
        runner.submit(
            task_id="task.installed-active-cancellation",
            goal="Wait for the retained owner cancellation request.",
            acceptance_criteria=("The fixed fake turn remains cancellable.",),
            snapshot_id=snapshot_id,
        )
    )
    controller = ProductRuntimeProcessController(
        root,
        RUNTIME,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        started = controller.start(
            _runtime_command("command.installed-active-cancellation.start", "START", 0)
        )
        assert started.wait_status == "RESOLVED"
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        owner = started.inspection.head.owner if started.inspection.head is not None else None
        assert owner is not None and owner.state == "RUNNING"
        assert owner.execution_basis == "CODEX_PROCESS_BOUND_V1"

        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                if ready_marker.read_bytes() == b"ready\n":
                    break
            except FileNotFoundError:
                pass
            time.sleep(0.05)
        assert ready_marker.read_bytes() == b"ready\n"

        request = ProductTaskCancellationRequest(
            project_id=project_id,
            task_id=task_key.task_id,
            client_request_id="request.installed-active-cancellation",
        )
        queued = resources.task_cancellations.register(
            request.canonical_request_json.encode("ascii")
        )
        assert queued.request == request
        assert queued.receipt.request_status == "REQUESTED"

        current = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            current = resources.tasks.get_task(task_key)
            if current is not None and current.task.state in (
                "COMPLETED",
                "FAILED",
                "CANCELLED",
            ):
                break
            time.sleep(0.05)
        assert current is not None and current.task.state == "CANCELLED"
        assert current.closure is not None
        assert interrupt_marker.read_bytes() == b"ready\n"
        assert current.current_run is not None

        scope = current.current_run
        stored_run = resources.execution.get_run_bundle(scope)
        assert stored_run is not None
        assert stored_run.bundle.run.state == "CANCELLED"
        assert len(stored_run.bundle.attempts) == 1
        attempt = stored_run.bundle.attempts[0]
        assert attempt.outcome == "CANCELLED"
        invocation = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
        assert invocation is not None and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result is not None
        assert result.outcome == "CANCELLED"
        assert result.process_terminated is True

        process_uses = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert process_uses.next_cursor is None
        task_uses = [
            record
            for record in process_uses.records
            if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
        ]
        assert len(task_uses) == 1
        assert [event.event_kind for event in task_uses[0].events] == ["OBSERVED"]

        ready_marker.unlink(missing_ok=True)
        interrupt_marker.unlink(missing_ok=True)
        stopped = controller.stop(
            _runtime_command("command.installed-active-cancellation.stop", "STOP", 1)
        )
        assert stopped.wait_status == "RESOLVED"
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.child_exit_code == 0
        assert stopped.inspection.lock_status == "AVAILABLE"
        drained = resources.invocations.list_process_uses(RUNTIME, 1, limit=16)
        assert drained.next_cursor is None and len(drained.records) == 2
        assert all(
            len(record.events) == 1 and record.events[0].event_kind == "OBSERVED"
            for record in drained.records
        )
    finally:
        ready_marker.unlink(missing_ok=True)
        interrupt_marker.unlink(missing_ok=True)
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)


def test_installed_wheel_controller_recovers_partial_proof_and_drains_stop(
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
import fcntl
import json
import os
import sqlite3
import sys
import time
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from pathlib import Path

import agent_harness
from agent_harness.contracts import GlobalInstructionBundle, RunScope
from agent_harness.contracts.runtime import RuntimeCommand, RuntimeCommandRecord
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.core.product_projection import RunDecision, end_product_run
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.providers import FakeProviderAdapter
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessController,
)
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
async def available_fake_quota(_profile_id):
    observed_at = datetime.now(UTC)
    evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="fixed fake partial recovery smoke",
        observed_at=observed_at,
        test_only=True,
    )
    return QuotaReading(
        observation=QuotaObservation(
            availability="AVAILABLE",
            billing="SUBSCRIPTION_INCLUDED",
            observed_at=observed_at,
            quota_evidence=evidence,
            billing_evidence=evidence,
        ),
        max_used_percent=10,
    )
runner._observer = available_fake_quota
key = asyncio.run(
    runner.submit(
        task_id="task.p3b.partial",
        goal="Keep this disposable task record across owner recovery.",
        acceptance_criteria=("The durable task and run remain readable.",),
        snapshot_id="snapshot.p3a",
    )
)
stop_key = asyncio.run(
    runner.submit(
        task_id="task.p3b.stop-drain",
        goal="Hold a fixed-fake owner recovery visit across STOP.",
        acceptance_criteria=("The Task remains unchanged while its visit drains.",),
        snapshot_id="snapshot.p3a",
    )
)
stop_scope = RunScope(
    project_id=stop_key.project_id, task_id=stop_key.task_id, run_id="run.1"
)
end_product_run(
    stop_scope,
    RunDecision(state="FAILED", decided_at=datetime.now(UTC)),
    execution_store=resources.execution,
    task_store=resources.tasks,
)
stop_run_before = resources.execution.get_run_bundle(stop_scope)
stop_task_before = resources.tasks.get_task(stop_key)
assert stop_run_before is not None and stop_run_before.bundle.run.state == "FAILED"
assert stop_run_before.bundle.steps == () and stop_run_before.bundle.attempts == ()
assert stop_task_before is not None and stop_task_before.task.state == "RUNNING"
async def park_task(task_key):
    with runner._lock(task_key):
        task_head = await runner._head(task_key)
        return await runner._set_task_state(
            task_head, "WAITING_FOR_APPROVAL", "Parked for the installed STOP drain fixture."
        )

awaiting_stop_task = asyncio.run(park_task(stop_key))
assert awaiting_stop_task.task.state == "WAITING_FOR_APPROVAL"
scope = RunScope(project_id=key.project_id, task_id=key.task_id, run_id="run.1")
before_task = resources.tasks.get_task(key)
before_run = resources.execution.get_run_bundle(scope)
before_workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert before_task is not None and before_run is not None
assert before_task.task.task_id == key.task_id
assert before_run.bundle.run.scope == scope
assert before_run.bundle.attempts == ()
task_keys = [key, stop_key]
for index in range(128):
    task_keys.append(asyncio.run(
        runner.submit(
            task_id=f"task.p3b.pending-{index:03d}",
            goal="Preserve this disposable pending Task across recovery.",
            acceptance_criteria=("The Task remains readable.",),
            snapshot_id="snapshot.p3a",
        )
    ))
with sqlite3.connect(resources.tasks._path) as connection:
    damaged_key = task_keys[-1]
    damaged_receipt = connection.execute(
        "SELECT write_id, receipt_json FROM write_receipts WHERE project_id=? AND task_id=? "
        "ORDER BY storage_revision DESC LIMIT 1",
        (damaged_key.project_id, damaged_key.task_id),
    ).fetchone()
assert damaged_receipt is not None
first_page = resources.tasks.list_project_tasks(key.project_id, after=None, page_size=128)
assert key.task_id in {record.task.task_id for record in first_page.items}
assert damaged_key.task_id not in {record.task.task_id for record in first_page.items}
with sqlite3.connect(resources.tasks._path) as connection:
    connection.execute(
        "UPDATE write_receipts SET receipt_json=? WHERE project_id=? AND task_id=? AND write_id=?",
        ("{", damaged_key.project_id, damaged_key.task_id, damaged_receipt[0]),
    )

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

class ProcessDied(BaseException):
    pass

class CrashFake(FakeProviderAdapter):
    async def execute(self, *_args, **_kwargs):
        raise ProcessDied()

runner._dispatch_handoff = None
runner._adapter_factory = lambda _context: CrashFake(fixture_test_only=True)
try:
    asyncio.run(runner.run(key))
except ProcessDied:
    pass
else:
    raise AssertionError("fixed-fake Task did not stop at the injected crash")
crashed_run = resources.execution.get_run_bundle(scope)
assert crashed_run is not None and len(crashed_run.bundle.attempts) == 1
crashed_task = resources.tasks.get_task(key)
assert crashed_task is not None
crashed_invocation = resources.invocations.get_invocation_for_attempt(
    scope, crashed_run.bundle.attempts[0].attempt_id
)
assert crashed_invocation is not None and crashed_invocation.phase == "DISPATCHED"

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
assert recovered.command is not None and recovered.command.outcome == "PENDING", (
    recovered.wait_status,
    recovered.command,
    recovered.inspection.head,
)
assert recovered.inspection.head is not None and recovered.inspection.head.owner is not None
assert recovered.inspection.head.owner.state == "RECOVERY_REQUIRED"
assert recovered.inspection.head.recovery_only is True
assert recovered.inspection.head.last_generation == 1
pending_after_first_failure = resources.control.get_command(second.command_id)
assert pending_after_first_failure is not None
assert pending_after_first_failure.command.command_id == second.command_id
assert pending_after_first_failure.command.operation == "START"
assert pending_after_first_failure.command.target_generation == 1
assert pending_after_first_failure.outcome == "PENDING"
first_partial = resources.tasks.get_task(key)
first_partial_run = resources.execution.get_run_bundle(scope)
first_partial_workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert first_partial is not None
assert first_partial_run is not None and len(first_partial_run.bundle.attempts) == 1
partial_attempt_id = first_partial_run.bundle.attempts[0].attempt_id
unknown_attempt_revisions = []
for revision in range(1, first_partial_run.storage_revision + 1):
    receipt = resources.execution.get_run_revision(scope, revision)
    if receipt is None:
        continue
    historical_attempt = next(
        (item for item in receipt.stored.bundle.attempts if item.attempt_id == partial_attempt_id),
        None,
    )
    if historical_attempt is not None and historical_attempt.outcome == "UNKNOWN":
        unknown_attempt_revisions.append(revision)
assert unknown_attempt_revisions, (
    partial_attempt_id,
    first_partial_run.storage_revision,
    tuple(unknown_attempt_revisions),
    first_partial_run.bundle.attempts[0].outcome,
)
assert first_partial_run.bundle.attempts[0].outcome == "FAILED", (
    partial_attempt_id,
    tuple(unknown_attempt_revisions),
    first_partial_run.bundle.attempts[0].outcome,
)
assert first_partial_run.bundle.attempts[0].outcome != crashed_run.bundle.attempts[0].outcome, (
    first_partial.task.state,
    crashed_task.task.state,
    first_partial_run.bundle.attempts[0].outcome,
    crashed_run.bundle.attempts[0].outcome,
)
history_before_final = []
for revision in range(1, 24):
    record = resources.control.get_owner_revision(1, revision)
    if record is None:
        break
    history_before_final.append(record.state)
assert "RECOVERY_REQUIRED" in history_before_final and "FAILED" not in history_before_final
after_first_failure = controller.inspect(second.command_id)
assert after_first_failure.process is not None and after_first_failure.process.status == "ABSENT"
assert after_first_failure.lock_status == "AVAILABLE"
retried = asyncio.run(asyncio.to_thread(controller.start, second))
assert retried.command is not None and retried.command.outcome == "PENDING"
assert retried.inspection.head is not None and retried.inspection.head.owner is not None
assert retried.inspection.head.owner.state == "RECOVERY_REQUIRED"
assert retried.inspection.head.recovery_only is True
assert retried.inspection.head.last_generation == 1
pending_after_retry = resources.control.get_command(second.command_id)
assert pending_after_retry == pending_after_first_failure
assert pending_after_retry is not None and pending_after_retry.outcome == "PENDING"
retry_task = resources.tasks.get_task(key)
retry_run = resources.execution.get_run_bundle(scope)
retry_workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert retry_task == first_partial
assert retry_run == first_partial_run
assert retry_workspace == first_partial_workspace
partial_proof_retry_unchanged = (
    retry_task == first_partial
    and retry_run == first_partial_run
    and retry_workspace == first_partial_workspace
)
assert partial_proof_retry_unchanged

asyncio.run(park_task(key))
first_partial = resources.tasks.get_task(key)
assert first_partial is not None and first_partial.task.state == "WAITING_FOR_APPROVAL"
before_task = first_partial
with sqlite3.connect(resources.tasks._path) as connection:
    connection.execute(
        "UPDATE write_receipts SET receipt_json=? WHERE project_id=? AND task_id=? AND write_id=?",
        (damaged_receipt[1], damaged_key.project_id, damaged_key.task_id, damaged_receipt[0]),
    )
async def park_pending_fixture_tasks():
    for pending_key in task_keys[2:]:
        await park_task(pending_key)

asyncio.run(park_pending_fixture_tasks())
assert all(
    resources.tasks.get_task(pending_key).task.state == "WAITING_FOR_APPROVAL"
    for pending_key in task_keys[2:]
)
task_lock_path = runner._lock_dir / stop_key.project_id / f"{stop_key.task_id}.lock"
lock_fd = -1
task_write_hold = None
try:
    recovery_deadline = time.monotonic() + 30.0
    recovered = asyncio.run(asyncio.to_thread(controller.start, second))
    recovery_launch_count = len(launches)
    while (
        recovered.command is not None
        and recovered.command.outcome == "PENDING"
        and time.monotonic() < recovery_deadline
    ):
        recovered = asyncio.run(asyncio.to_thread(controller.start, second))
        assert len(launches) == recovery_launch_count
    assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED"
    assert recovered.command.command.command_id == second.command_id
    assert recovered.command.command.execution_basis == "FIXED_FAKE_V1"
    assert recovered.command.runtime_state == "RUNNING"
    assert recovered.inspection.head is not None and recovered.inspection.head.owner is not None
    assert recovered.inspection.head.owner.identity.generation == 2
    assert recovered.inspection.head.owner.state == "RUNNING"
    launch_count_before_drain = len(launches)

    async def hold_failed_run_closure_write():
        with runner._lock(stop_key):
            task_head = await runner._head(stop_key)
            assert task_head.task.state == "WAITING_FOR_APPROVAL"
            stored_run = await runner._bundle(stop_scope)
            assert stored_run.bundle.run.state == "FAILED"
            assert stored_run.bundle.steps == () and stored_run.bundle.attempts == ()
            await runner._set_task_state(
                task_head, "RUNNING", "Exercise the fixed-child STOP drain."
            )
            connection = sqlite3.connect(resources.tasks._path, timeout=0.1)
            connection.execute("BEGIN IMMEDIATE")
            return connection

    task_write_hold = asyncio.run(hold_failed_run_closure_write())

    lock_fd = os.open(task_lock_path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    lock_deadline = time.monotonic() + 15.0
    task_lock_contended = False
    while time.monotonic() < lock_deadline:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            task_lock_contended = True
            break
        else:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            time.sleep(0.01)
    if not task_lock_contended:
        diagnostic_inspection = controller.inspect(second.command_id)
        diagnostic_task = resources.tasks.get_task(stop_key)
        diagnostic_owner = (
            None if diagnostic_inspection.head is None else diagnostic_inspection.head.owner
        )
        raise AssertionError(
            "installed child did not acquire the terminal-Run Task lock: "
            + json.dumps(
                {
                    "owner_state": (
                        None if diagnostic_owner is None else diagnostic_owner.state
                    ),
                    "process_status": (
                        None
                        if diagnostic_inspection.process is None
                        else diagnostic_inspection.process.status
                    ),
                    "lock_status": diagnostic_inspection.lock_status,
                    "task_state": (
                        None if diagnostic_task is None else diagnostic_task.task.state
                    ),
                    "candidates": [
                        {
                            "command_id": candidate.command_id,
                            "pid": candidate.process.pid,
                            "returncode": candidate.process.poll(),
                        }
                        for candidate in controller._candidates
                    ],
                },
                sort_keys=True,
            )
        )
    held_task = resources.tasks.get_task(stop_key)
    assert held_task is not None and held_task.task.state == "RUNNING"
    held_run = resources.execution.get_run_bundle(stop_scope)
    assert held_run is not None and held_run.bundle.run.state == "FAILED"

    stop = RuntimeCommand(
        command_id="command.p3b.stop-drain",
        runtime_id=runtime_id,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=2,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(milliseconds=250),
    )
    timed_out_stop = controller.stop(stop)
    assert timed_out_stop.wait_status == "TIMED_OUT"
    assert timed_out_stop.command is not None and timed_out_stop.command.outcome == "PENDING"
    assert timed_out_stop.inspection.head is not None
    assert timed_out_stop.inspection.head.owner is not None
    assert timed_out_stop.inspection.head.owner.state == "STOPPING"
    assert timed_out_stop.inspection.process is not None
    assert timed_out_stop.inspection.process.status == "MATCH"
    assert timed_out_stop.inspection.lock_status == "CONTENDED"

    replacement = RuntimeCommand(
        command_id="command.p3b.replacement-during-drain",
        runtime_id=runtime_id,
        actor_ref="user.owner",
        operation="START",
        target_generation=2,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(milliseconds=250),
        execution_basis="FIXED_FAKE_V1",
    )
    replacement_inspection = controller.inspect("command.p3b.stop-drain")
    assert replacement_inspection.status == "KNOWN"
    assert replacement_inspection.head is not None
    assert replacement_inspection.head.owner is not None
    assert replacement_inspection.head.owner.state == "STOPPING"
    assert replacement_inspection.process is not None
    assert replacement_inspection.process.status == "MATCH"
    assert replacement_inspection.lock_status == "CONTENDED"
    replacement_record = RuntimeCommandRecord(command=replacement, outcome="PENDING")
    replacement_probe = replacement_inspection.model_copy(update={"command": replacement_record})
    replacement_launch_refused = not controller._can_launch(
        replacement, replacement_record, replacement_probe
    )
    assert replacement_launch_refused
    assert len(launches) == launch_count_before_drain
finally:
    if task_write_hold is not None:
        task_write_hold.rollback()
        task_write_hold.close()
    if lock_fd >= 0:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

drain_deadline = time.monotonic() + 5.0
drained = controller.inspect("command.p3b.stop-drain")
while time.monotonic() < drain_deadline:
    command_record = drained.command
    owner = None if drained.head is None else drained.head.owner
    if (
        command_record is not None
        and command_record.outcome == "SUCCEEDED"
        and owner is not None
        and owner.state == "STOPPED"
        and drained.process is not None
        and drained.process.status == "ABSENT"
        and drained.lock_status == "AVAILABLE"
    ):
        break
    time.sleep(0.02)
    drained = controller.inspect("command.p3b.stop-drain")
assert drained.command is not None and drained.command.outcome == "SUCCEEDED"
assert drained.head is not None and drained.head.owner is not None
assert drained.head.owner.identity.generation == 2
assert drained.head.owner.state == "STOPPED"
assert drained.process is not None and drained.process.status == "ABSENT"
assert drained.lock_status == "AVAILABLE"
drained_task = resources.tasks.get_task(stop_key)
drained_run = resources.execution.get_run_bundle(stop_scope)
assert drained_task is not None and drained_task.task.state == "FAILED"
assert drained_task.closure is not None
assert drained_run is not None and drained_run.bundle.run.state == "FAILED"
assert drained_run.bundle.attempts == ()
assert resources.invocations.get_invocation_for_attempt(stop_scope, "attempt.1.1") is None
final_partial_task = resources.tasks.get_task(key)
final_partial_run = resources.execution.get_run_bundle(scope)
final_partial_workspace = resources.workspace_managers[0].validate_binding(key.task_id)
assert final_partial_task == first_partial
assert final_partial_run == first_partial_run
assert final_partial_workspace == first_partial_workspace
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
    "owner_history_before_final": history_before_final,
    "pending_start_unchanged_after_retry": pending_after_retry == pending_after_first_failure,
    "partial_proof_retry_unchanged": partial_proof_retry_unchanged,
    "partial_proof_final_idempotent": (
        final_partial_task == first_partial and final_partial_run == first_partial_run
    ),
    "crashed_attempt_outcome": crashed_run.bundle.attempts[0].outcome,
    "partial_attempt_outcome": first_partial_run.bundle.attempts[0].outcome,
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
    "stop_drain_timeout": timed_out_stop.wait_status,
    "replacement_launch_gate_refused_during_drain": replacement_launch_refused,
    "stop_drain_owner_state": drained.head.owner.state,
    "stop_drain_process_absent": drained.process.status == "ABSENT",
    "stop_drain_lock_available": drained.lock_status == "AVAILABLE",
    "stop_drain_task_state": drained_task.task.state,
    "stop_drain_task_closed": drained_task.closure is not None,
    "stop_drain_run_state": drained_run.bundle.run.state,
    "stop_drain_attempts": len(drained_run.bundle.attempts),
    "stop_drain_invocation_absent": (
        resources.invocations.get_invocation_for_attempt(stop_scope, "attempt.1.1") is None
    ),
}))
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
    assert report["pending_start_unchanged_after_retry"] is True
    assert report["partial_proof_retry_unchanged"] is True
    assert report["partial_proof_final_idempotent"] is True
    assert report["crashed_attempt_outcome"] != report["partial_attempt_outcome"]
    assert "FAILED" not in report["owner_history_before_final"]
    assert "RECOVERY_REQUIRED" in report["owner_history"]
    assert "FAILED" in report["owner_history"]
    assert report["task_id_stable"] is True
    assert report["run_id_stable"] is True
    assert report["workspace_exists"] is True
    assert report["steps_after"] == 1
    assert report["attempts_after"] == 1
    assert report["invocations_after"] == 1
    assert report["attempts_after"] == report["invocations_after"]
    assert report["stop_drain_timeout"] == "TIMED_OUT"
    assert report["replacement_launch_gate_refused_during_drain"] is True
    assert report["stop_drain_owner_state"] == "STOPPED"
    assert report["stop_drain_process_absent"] is True
    assert report["stop_drain_lock_available"] is True
    assert report["stop_drain_task_state"] == "FAILED"
    assert report["stop_drain_task_closed"] is True
    assert report["stop_drain_run_state"] == "FAILED"
    assert report["stop_drain_attempts"] == 0
    assert report["stop_drain_invocation_absent"] is True
    print(json.dumps(report, sort_keys=True))


def test_installed_wheel_child_crash_during_stop_preserves_unknown_stop(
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
import fcntl
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from pathlib import Path

import agent_harness
from agent_harness.contracts import GlobalInstructionBundle, RunScope
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.core.product_projection import RunDecision, end_product_run
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.runtime.local import LocalOwnerLock, ProcessObservation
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

LocalOwnerLock(root).acquire().close()
resources = ProductRuntimeResourceFactory(root, runtime_id).open_existing()
build_product_snapshot(
    resources.catalog,
    resources.configuration,
    project_id="project.alpha",
    agent_ids=("agent.fake",),
    global_instructions=GlobalInstructionBundle(
        bundle_id="instructions.p3-crash", revision=1, text="Offline STOP crash fixture."
    ),
    snapshot_id="snapshot.p3-crash",
    created_at=datetime.now(UTC),
)
runner = resources.bindings[0].runner
async def available_fake_quota(_profile_id):
    observed_at = datetime.now(UTC)
    evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="fixed fake STOP crash fixture",
        observed_at=observed_at,
        test_only=True,
    )
    return QuotaReading(
        observation=QuotaObservation(
            availability="AVAILABLE",
            billing="SUBSCRIPTION_INCLUDED",
            observed_at=observed_at,
            quota_evidence=evidence,
            billing_evidence=evidence,
        ),
        max_used_percent=10,
    )
runner._observer = available_fake_quota
key = asyncio.run(
    runner.submit(
        task_id="task.p3-crash.stop",
        goal="Exercise Task closure during installed child STOP.",
        acceptance_criteria=("The terminal Run is closed after drain.",),
        snapshot_id="snapshot.p3-crash",
    )
)
scope = RunScope(project_id=key.project_id, task_id=key.task_id, run_id="run.1")
end_product_run(
    scope,
    RunDecision(state="FAILED", decided_at=datetime.now(UTC)),
    execution_store=resources.execution,
    task_store=resources.tasks,
)
async def park_task():
    with runner._lock(key):
        head = await runner._head(key)
        return await runner._set_task_state(
            head, "WAITING_FOR_APPROVAL", "Park until the child is ready for STOP."
        )
parked = asyncio.run(park_task())
assert parked.task.state == "WAITING_FOR_APPROVAL"
assert resources.execution.get_run_bundle(scope).bundle.attempts == ()

controller = ProductRuntimeProcessController(root, runtime_id)
task_write_hold = None
task_lock_fd = -1
stop_executor = None
owner_lock_hold = None
def cleanup():
    global task_write_hold, task_lock_fd, owner_lock_hold
    if task_write_hold is not None:
        try:
            task_write_hold.rollback()
            task_write_hold.close()
        except Exception:
            pass
        task_write_hold = None
    if task_lock_fd >= 0:
        try:
            fcntl.flock(task_lock_fd, fcntl.LOCK_UN)
            os.close(task_lock_fd)
        except Exception:
            pass
        task_lock_fd = -1
    if owner_lock_hold is not None:
        try:
            owner_lock_hold.close()
        except Exception:
            pass
        owner_lock_hold = None
    try:
        inspection = controller.inspect()
        owner = None if inspection.head is None else inspection.head.owner
        if owner is not None and owner.state == "RUNNING":
            command = RuntimeCommand(
                command_id="command.p3-crash.cleanup",
                runtime_id=runtime_id,
                actor_ref="user.owner",
                operation="STOP",
                target_generation=owner.identity.generation,
                requested_at=datetime.now(UTC),
                deadline=datetime.now(UTC) + timedelta(seconds=5),
            )
            controller.stop(command)
    except Exception:
        pass
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.kill()
            candidate.process.wait(timeout=5)
atexit.register(cleanup)

first = RuntimeCommand(
    command_id="command.p3-crash.first",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=0,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=30),
)
started = controller.start(first)
assert started.command is not None and started.command.outcome == "SUCCEEDED"
assert started.command.command.execution_basis == "FIXED_FAKE_V1"
assert started.inspection.head is not None and started.inspection.head.owner is not None
old_owner = started.inspection.head.owner
assert old_owner.identity.generation == 1 and old_owner.state == "RUNNING"

async def expose_terminal_run_to_scheduler():
    with runner._lock(key):
        head = await runner._head(key)
        assert head.task.state == "WAITING_FOR_APPROVAL"
        await runner._set_task_state(
            head, "RUNNING", "Start the blocked terminal-Run closure visit."
        )
        connection = sqlite3.connect(resources.tasks._path, timeout=0.1)
        connection.execute("BEGIN IMMEDIATE")
        return connection
task_write_hold = asyncio.run(expose_terminal_run_to_scheduler())

task_lock_path = runner._lock_dir / key.project_id / f"{key.task_id}.lock"
task_lock_fd = os.open(task_lock_path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
task_lock_deadline = time.monotonic() + 10
task_lock_contended = False
while time.monotonic() < task_lock_deadline:
    try:
        fcntl.flock(task_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        task_lock_contended = True
        break
    else:
        fcntl.flock(task_lock_fd, fcntl.LOCK_UN)
        time.sleep(0.01)
assert task_lock_contended, "installed child did not enter the Task closure visit"

stop = RuntimeCommand(
    command_id="command.p3-crash.stop",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="STOP",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=20),
)
stop_executor = ThreadPoolExecutor(max_workers=1)
stop_future = stop_executor.submit(controller.stop, stop)
stopping_deadline = time.monotonic() + 5
stopping = controller.inspect(stop.command_id)
while time.monotonic() < stopping_deadline:
    owner = None if stopping.head is None else stopping.head.owner
    if owner is not None and owner.state == "STOPPING":
        break
    time.sleep(0.01)
    stopping = controller.inspect(stop.command_id)
assert stopping.status == "KNOWN"
assert stopping.command is not None and stopping.command.outcome == "PENDING"
assert stopping.head is not None and stopping.head.owner is not None
assert stopping.head.owner.identity == old_owner.identity
assert stopping.head.owner.state == "STOPPING"
assert stopping.process is not None and stopping.process.status == "MATCH"
assert stopping.lock_status == "CONTENDED"
held_task = resources.tasks.get_task(key)
held_run = resources.execution.get_run_bundle(scope)
assert held_task is not None and held_task.task.state == "RUNNING"
assert held_task.closure is None
assert held_run is not None and held_run.bundle.run.state == "FAILED"
assert held_run.bundle.attempts == ()

child = next(
    candidate.process
    for candidate in controller._candidates
    if candidate.process.pid == old_owner.process.pid
)
child.kill()
child.wait(timeout=5)
stop_result = stop_future.result(timeout=10)
assert stop_result.wait_status == "TIMED_OUT"
assert stop_result.command is not None and stop_result.command.outcome == "PENDING"
stop_executor.shutdown(wait=True)
stop_executor = None
after_death = controller.inspect(stop.command_id)
assert after_death.command is not None and after_death.command.outcome == "PENDING"
assert after_death.head is not None and after_death.head.owner is not None
assert after_death.head.owner.identity == old_owner.identity
assert after_death.head.owner.state == "STOPPING"
assert after_death.process is not None and after_death.process.status == "ABSENT"
assert after_death.lock_status == "AVAILABLE"
assert not controller._stop_succeeded(stop, after_death)
dead_task = resources.tasks.get_task(key)
dead_run = resources.execution.get_run_bundle(scope)
assert dead_task is not None and dead_task.task.state == "RUNNING"
assert dead_task.closure is None
assert dead_run is not None and dead_run.bundle.run.state == "FAILED"
assert dead_run.bundle.attempts == ()
assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None

task_write_hold.rollback()
task_write_hold.close()
task_write_hold = None
fcntl.flock(task_lock_fd, fcntl.LOCK_UN)
os.close(task_lock_fd)
task_lock_fd = -1

second = RuntimeCommand(
    command_id="command.p3-crash.recovery",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=60),
)
recovery_deadline = time.monotonic() + 30
launch_count_before_unknown_observation = len(controller._candidates)
actual_observer = controller._observe_owner
controller._observe_owner = lambda _head: ProcessObservation(
    requested_identity=old_owner.process,
    observed_at=datetime.now(UTC),
    status="UNKNOWN",
    diagnostic="injected parent-side process observation uncertainty",
)
try:
    uncertain_start = controller.start(second)
    uncertain_inspection = controller.inspect(second.command_id)
    uncertain_stop_record = resources.control.get_command(stop.command_id)
    assert uncertain_start.wait_status == "TIMED_OUT"
    assert uncertain_start.command is not None and uncertain_start.command.outcome == "PENDING"
    assert uncertain_start.spawned_candidate is False
    assert uncertain_inspection.status == "UNKNOWN"
    assert uncertain_inspection.command is not None
    assert uncertain_inspection.command.outcome == "PENDING"
    assert uncertain_inspection.head is not None and uncertain_inspection.head.owner is not None
    assert uncertain_inspection.head.owner.identity == old_owner.identity
    assert uncertain_inspection.head.owner.state == "STOPPING"
    assert uncertain_inspection.process is not None
    assert uncertain_inspection.process.status == "UNKNOWN"
    assert uncertain_inspection.lock_status == "AVAILABLE"
    assert uncertain_stop_record is not None and uncertain_stop_record.outcome == "PENDING"
    assert len(controller._candidates) == launch_count_before_unknown_observation
finally:
    controller._observe_owner = actual_observer

launch_count_before_unknown_lock = len(controller._candidates)
actual_lock_observer = controller._observe_lock
controller._observe_lock = lambda: "UNKNOWN"
try:
    unknown_lock_start = controller.start(second)
    unknown_lock_inspection = controller.inspect(second.command_id)
    unknown_lock_stop_record = resources.control.get_command(stop.command_id)
    assert unknown_lock_start.wait_status == "TIMED_OUT"
    assert unknown_lock_start.command is not None
    assert unknown_lock_start.command.outcome == "PENDING"
    assert unknown_lock_start.spawned_candidate is False
    assert unknown_lock_inspection.status == "UNKNOWN"
    assert unknown_lock_inspection.command is not None
    assert unknown_lock_inspection.command.outcome == "PENDING"
    assert unknown_lock_inspection.head is not None
    assert unknown_lock_inspection.head.owner is not None
    assert unknown_lock_inspection.head.owner.identity == old_owner.identity
    assert unknown_lock_inspection.head.owner.state == "STOPPING"
    assert unknown_lock_inspection.process is not None
    assert unknown_lock_inspection.process.status == "ABSENT"
    assert unknown_lock_inspection.lock_status == "UNKNOWN"
    assert unknown_lock_stop_record is not None
    assert unknown_lock_stop_record.outcome == "PENDING"
    assert len(controller._candidates) == launch_count_before_unknown_lock
finally:
    controller._observe_lock = actual_lock_observer

launch_count_before_lock_hold = len(controller._candidates)
owner_lock_hold = LocalOwnerLock(root, existing_only=True).acquire()
try:
    delayed_start = controller.start(second)
    delayed_inspection = controller.inspect(second.command_id)
    delayed_stop_record = resources.control.get_command(stop.command_id)
    assert delayed_start.wait_status == "TIMED_OUT"
    assert delayed_start.command is not None and delayed_start.command.outcome == "PENDING"
    assert delayed_start.spawned_candidate is False
    assert delayed_inspection.status == "KNOWN"
    assert delayed_inspection.command is not None
    assert delayed_inspection.command.outcome == "PENDING"
    assert delayed_inspection.process is not None
    assert delayed_inspection.process.status == "ABSENT"
    assert delayed_inspection.lock_status == "CONTENDED"
    assert delayed_stop_record is not None and delayed_stop_record.outcome == "PENDING"
    assert len(controller._candidates) == launch_count_before_lock_hold
finally:
    owner_lock_hold.close()
    owner_lock_hold = None

recovered = controller.start(second)
launch_count = len(controller._candidates)
while (
    recovered.command is not None
    and recovered.command.outcome == "PENDING"
    and time.monotonic() < recovery_deadline
):
    recovered = controller.start(second)
    assert len(controller._candidates) == launch_count
assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED", (
    recovered.wait_status,
    recovered.command,
    recovered.inspection.head,
)
assert recovered.command.command.command_id == second.command_id
assert recovered.command.command.execution_basis == "FIXED_FAKE_V1"
assert recovered.inspection.head is not None and recovered.inspection.head.owner is not None
assert recovered.inspection.head.owner.identity.generation == 2
assert recovered.inspection.head.owner.state == "RUNNING"
old_stop_record = resources.control.get_command(stop.command_id)
assert old_stop_record is not None and old_stop_record.outcome == "UNKNOWN"
run_after_restart = resources.execution.get_run_bundle(scope)
assert run_after_restart is not None and run_after_restart.bundle.run.state == "FAILED"
assert run_after_restart.bundle.attempts == ()
assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None

final_stop = RuntimeCommand(
    command_id="command.p3-crash.final-stop",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="STOP",
    target_generation=2,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=20),
)
stopped = controller.stop(final_stop)
assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
assert stopped.inspection.head is not None and stopped.inspection.head.owner is not None
assert stopped.inspection.head.owner.state == "STOPPED"
assert stopped.inspection.process is not None
assert stopped.inspection.lock_status == "AVAILABLE"
print(json.dumps({
    "package_path": str(package_path),
    "old_generation": old_owner.identity.generation,
    "old_stop_outcome_after_child_death": after_death.command.outcome,
    "old_owner_state_after_child_death": after_death.head.owner.state,
    "old_process_after_child_death": after_death.process.status,
    "old_owner_lock_after_child_death": after_death.lock_status,
    "unknown_start_wait_status": uncertain_start.wait_status,
    "unknown_start_pending": uncertain_start.command.outcome == "PENDING",
    "unknown_start_spawned_candidate": uncertain_start.spawned_candidate,
    "unknown_start_process_status": uncertain_inspection.process.status,
    "unknown_start_inspection_status": uncertain_inspection.status,
    "unknown_start_owner_state": uncertain_inspection.head.owner.state,
    "unknown_start_owner_generation": uncertain_inspection.head.owner.identity.generation,
    "unknown_start_lock_status": uncertain_inspection.lock_status,
    "unknown_start_old_stop_outcome": uncertain_stop_record.outcome,
    "unknown_start_candidate_count_unchanged": (
        len(controller._candidates) == launch_count_before_unknown_observation
    ),
    "unknown_lock_start_wait_status": unknown_lock_start.wait_status,
    "unknown_lock_start_pending": unknown_lock_start.command.outcome == "PENDING",
    "unknown_lock_start_spawned_candidate": unknown_lock_start.spawned_candidate,
    "unknown_lock_start_process_status": unknown_lock_inspection.process.status,
    "unknown_lock_start_inspection_status": unknown_lock_inspection.status,
    "unknown_lock_start_owner_state": unknown_lock_inspection.head.owner.state,
    "unknown_lock_start_owner_generation": unknown_lock_inspection.head.owner.identity.generation,
    "unknown_lock_start_lock_status": unknown_lock_inspection.lock_status,
    "unknown_lock_start_old_stop_outcome": unknown_lock_stop_record.outcome,
    "unknown_lock_start_candidate_count_unchanged": (
        len(controller._candidates) == launch_count_before_unknown_lock
    ),
    "delayed_start_wait_status": delayed_start.wait_status,
    "delayed_start_pending": delayed_start.command.outcome == "PENDING",
    "delayed_start_spawned_candidate": delayed_start.spawned_candidate,
    "delayed_start_process_status": delayed_inspection.process.status,
    "delayed_start_lock_status": delayed_inspection.lock_status,
    "delayed_start_old_stop_outcome": delayed_stop_record.outcome,
    "delayed_start_candidate_count_unchanged": (
        len(controller._candidates) == launch_count_before_lock_hold
    ),
    "task_lock_contended_before_stop": task_lock_contended,
    "task_state_while_closure_blocked": held_task.task.state,
    "task_state_after_death": dead_task.task.state,
    "run_state": run_after_restart.bundle.run.state,
    "attempts": len(run_after_restart.bundle.attempts),
    "invocation_absent": (
        resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
    ),
    "retained_stop_after_recovery": old_stop_record.outcome,
    "recovered_generation": recovered.inspection.head.owner.identity.generation,
    "final_owner_state": stopped.inspection.head.owner.state,
    "final_process_status": stopped.inspection.process.status,
}))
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
    assert smoke.returncode == 0, f"installed crash smoke failed:\n{smoke.stdout}\n{smoke.stderr}"
    report = json.loads(smoke.stdout)
    assert report["old_generation"] == 1
    assert report["old_stop_outcome_after_child_death"] == "PENDING"
    assert report["old_owner_state_after_child_death"] == "STOPPING"
    assert report["old_process_after_child_death"] == "ABSENT"
    assert report["old_owner_lock_after_child_death"] == "AVAILABLE"
    assert report["unknown_start_wait_status"] == "TIMED_OUT"
    assert report["unknown_start_pending"] is True
    assert report["unknown_start_spawned_candidate"] is False
    assert report["unknown_start_process_status"] == "UNKNOWN"
    assert report["unknown_start_inspection_status"] == "UNKNOWN"
    assert report["unknown_start_owner_state"] == "STOPPING"
    assert report["unknown_start_owner_generation"] == 1
    assert report["unknown_start_lock_status"] == "AVAILABLE"
    assert report["unknown_start_old_stop_outcome"] == "PENDING"
    assert report["unknown_start_candidate_count_unchanged"] is True
    assert report["unknown_lock_start_wait_status"] == "TIMED_OUT"
    assert report["unknown_lock_start_pending"] is True
    assert report["unknown_lock_start_spawned_candidate"] is False
    assert report["unknown_lock_start_process_status"] == "ABSENT"
    assert report["unknown_lock_start_inspection_status"] == "UNKNOWN"
    assert report["unknown_lock_start_owner_state"] == "STOPPING"
    assert report["unknown_lock_start_owner_generation"] == 1
    assert report["unknown_lock_start_lock_status"] == "UNKNOWN"
    assert report["unknown_lock_start_old_stop_outcome"] == "PENDING"
    assert report["unknown_lock_start_candidate_count_unchanged"] is True
    assert report["delayed_start_wait_status"] == "TIMED_OUT"
    assert report["delayed_start_pending"] is True
    assert report["delayed_start_spawned_candidate"] is False
    assert report["delayed_start_process_status"] == "ABSENT"
    assert report["delayed_start_lock_status"] == "CONTENDED"
    assert report["delayed_start_old_stop_outcome"] == "PENDING"
    assert report["delayed_start_candidate_count_unchanged"] is True
    assert report["task_lock_contended_before_stop"] is True
    assert report["task_state_while_closure_blocked"] == "RUNNING"
    assert report["task_state_after_death"] == "RUNNING"
    assert report["run_state"] == "FAILED"
    assert report["attempts"] == 0
    assert report["invocation_absent"] is True
    assert report["retained_stop_after_recovery"] == "UNKNOWN"
    assert report["recovered_generation"] == 2
    assert report["final_owner_state"] == "STOPPED"


def test_installed_wheel_inherited_owner_lock_blocks_same_start_retry(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    root, _first = _startup_root(tmp_path, command_id="command.p3e.inherited-lock.first")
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
import os
import select
import signal
import subprocess
import sys
import atexit
import time
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from pathlib import Path

import agent_harness
import agent_harness.runtime.product_process_controller as process_controller_module
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.state.runtime_control import BeginStop, RuntimeControlWriteRequest
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
package_path = Path(agent_harness.__file__).resolve()
distribution_path = Path(distribution("agent-harness").locate_file("agent_harness")).resolve()
external_root = Path(sys.prefix).resolve()
assert sys.version_info[:3] == (3, 13, 12)
assert external_root in package_path.parents
assert external_root in distribution_path.parents
assert checkout not in package_path.parents

runtime_id = "runtime.local"
service = ProductRuntimeCommandService(root, runtime_id)
first_record = service.get_command("command.p3e.inherited-lock.first")
assert first_record is not None and first_record.command.operation == "START"
controller = ProductRuntimeProcessController(root, runtime_id)
def kill_candidates():
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.send_signal(signal.SIGKILL)
            candidate.process.wait(timeout=10)

atexit.register(kill_candidates)
first_result = controller.start(first_record.command)
assert first_result.command is not None
assert first_result.command.outcome == "SUCCEEDED"
assert first_result.command.runtime_state == "RUNNING"
assert first_result.command.acknowledged_by is not None
assert first_result.command.acknowledged_by.generation == 1
old_child = controller._candidates[-1].process
assert old_child.poll() is None

running = controller.inspect(first_record.command.command_id)
assert running.head is not None and running.head.owner is not None
owner_identity = running.head.owner.identity
owner_process = running.head.owner.process
assert owner_identity.generation == 1
assert running.process is not None and running.process.status == "MATCH"
assert running.process.requested_identity == owner_process
assert running.process.observed_identity == owner_process
old_child.send_signal(signal.SIGSTOP)
stop_deadline = time.monotonic() + 10
stopped_owner = None
while time.monotonic() < stop_deadline:
    observation = controller.inspect(first_record.command.command_id)
    if (
        observation.process is not None
        and observation.process.status == "MATCH"
        and observation.process.requested_identity == owner_process
        and observation.process.observed_identity == owner_process
        and observation.process.process_state == "T"
    ):
        stopped_owner = observation
        break
    time.sleep(0.05)
assert stopped_owner is not None, "exact generation-1 owner did not enter stopped state"
assert stopped_owner.head is not None and stopped_owner.head.owner is not None
assert stopped_owner.head.owner.identity == owner_identity
assert stopped_owner.head.owner.state == "RUNNING"
assert stopped_owner.lock_status == "CONTENDED"

stop_id = "command.p3e.inherited-lock.old-stop"
now = datetime.now(UTC)
old_stop = RuntimeCommand(
    command_id=stop_id,
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="STOP",
    target_generation=1,
    requested_at=now,
    deadline=now + timedelta(hours=1),
)
service.register(old_stop)
control = SQLiteRuntimeControlStore(
    root / "runtime-control.sqlite",
    runtime_id,
    mode="PRODUCT_DISPATCH",
    existing_only=True,
)
head = control.get_head()
assert head.owner is not None and head.owner.state == "RUNNING"
assert head.owner.identity == owner_identity
assert head.owner.process == owner_process
control.apply(
    RuntimeControlWriteRequest(
        write_id="write.p3e.inherited-lock.begin-stop",
        runtime_id=runtime_id,
        expected_revision=head.revision,
        operation=BeginStop(command_id=stop_id, owner_identity=head.owner.identity),
    )
)

old_child.kill()
assert old_child.wait(timeout=10) is not None
after_death = controller.inspect(stop_id)
assert after_death.process is not None and after_death.process.status == "ABSENT"
assert after_death.process.requested_identity == owner_process
assert after_death.lock_status == "AVAILABLE"
assert after_death.command is not None and after_death.command.outcome == "PENDING"
assert after_death.head is not None and after_death.head.owner is not None
assert after_death.head.owner.identity == owner_identity
assert after_death.head.owner.process == owner_process
assert after_death.head.owner.state == "STOPPING"
assert after_death.head.stop_command is not None
assert after_death.head.stop_command.command.command_id == stop_id
assert after_death.head.stop_command.outcome == "PENDING"

retry = RuntimeCommand(
    command_id="command.p3e.inherited-lock.retry",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(hours=1),
)

# This helper simulates an inherited duplicate of one open flock description that outlives the
# original lease. It does not prove that Product creates such a fork or establish process-tree
# containment.
holder_code = (
    "import os,sys; fd=int(sys.argv[1]); os.fstat(fd); "
    "sys.stdout.write('ready\\n'); sys.stdout.flush(); "
    "sys.stdin.readline(); os.close(fd)"
)
lease = LocalOwnerLock(root).acquire()
assert lease._lock_fd is not None
holder_fd = os.dup(lease._lock_fd)
holder = subprocess.Popen(
    [sys.executable, "-I", "-c", holder_code, str(holder_fd)],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    close_fds=True,
    pass_fds=(holder_fd,),
)
os.close(holder_fd)
try:
    ready, _, _ = select.select([holder.stdout], [], [], 10)
    assert ready, "inherited lock holder did not become ready"
    assert holder.stdout is not None and holder.stdout.readline().strip() == "ready"
    lease.close()

    prior_budget = process_controller_module._COMMAND_SECONDS
    process_controller_module._COMMAND_SECONDS = 0.1
    try:
        blocked = controller.start(retry)
    finally:
        process_controller_module._COMMAND_SECONDS = prior_budget
    assert blocked.wait_status == "TIMED_OUT"
    assert not blocked.spawned_candidate
    assert blocked.command is not None and blocked.command.outcome == "PENDING"
    assert blocked.command.command.command_id == retry.command_id
    assert blocked.inspection.status == "KNOWN"
    assert blocked.inspection.head is not None
    assert blocked.inspection.head.owner is not None
    assert blocked.inspection.head.owner.state == "STOPPING"
    assert blocked.inspection.head.stop_command is not None
    assert blocked.inspection.head.stop_command.command.command_id == stop_id
    assert blocked.inspection.head.stop_command.outcome == "PENDING"
    assert blocked.inspection.process is not None
    assert blocked.inspection.process.status == "ABSENT"
    assert blocked.inspection.lock_status == "CONTENDED"
    assert controller._candidates == []
    assert service.get_command(stop_id).outcome == "PENDING"

    assert holder.stdin is not None
    holder.stdin.write("release\n")
    holder.stdin.flush()
    assert holder.wait(timeout=10) == 0
    holder.stdout.close()
    holder.stdin.close()
    holder.stderr.close()
    released = controller.inspect(retry.command_id)
    assert released.lock_status == "AVAILABLE"

    recovered = controller.start(retry)
    assert recovered.command is not None
    assert recovered.command.outcome == "SUCCEEDED"
    assert recovered.command.runtime_state == "RUNNING"
    assert recovered.command.acknowledged_by is not None
    assert recovered.command.acknowledged_by.generation == 2
    assert service.get_command(stop_id).outcome == "UNKNOWN"

    final_stop = RuntimeCommand(
        command_id="command.p3e.inherited-lock.final-stop",
        runtime_id=runtime_id,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=2,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
    )
    stopped = controller.stop(final_stop)
    assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
    assert stopped.command.runtime_state == "STOPPED"
    assert stopped.inspection.lock_status == "AVAILABLE"
finally:
    if lease._lock_fd is not None:
        lease.close()
    if holder.poll() is None:
        if holder.stdin is not None:
            holder.stdin.write("release\n")
            holder.stdin.flush()
        try:
            holder.wait(timeout=10)
        except subprocess.TimeoutExpired:
            holder.kill()
            holder.wait(timeout=10)
    if holder.stdout is not None:
        holder.stdout.close()
    if holder.stdin is not None:
        holder.stdin.close()
    if holder.stderr is not None:
        holder.stderr.close()
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.send_signal(signal.SIGKILL)
            candidate.process.wait(timeout=10)
"""
    completed = subprocess.run(
        [str(external_python), "-I", "-c", script, str(root), str(checkout)],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert completed.returncode == 0, f"{completed.stdout}\n{completed.stderr}"
    assert completed.stderr == ""


def test_installed_wheel_claim_failures_recover_with_durable_facts(
    tmp_path: Path,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    root, first = _startup_root(tmp_path, command_id="command.p3h.first")
    hard_exit_root_dir = tmp_path / "hard-exit"
    hard_exit_root_dir.mkdir()
    hard_exit_root, hard_exit_first = _startup_root(
        hard_exit_root_dir, command_id="command.p3h.hard-exit-first"
    )
    before_claim_root_dir = tmp_path / "before-claim"
    before_claim_root_dir.mkdir()
    before_claim_root, before_claim_first = _startup_root(
        before_claim_root_dir, command_id="command.p3i.before-claim-first"
    )
    before_spawn_root_dir = tmp_path / "before-spawn"
    before_spawn_root_dir.mkdir()
    before_spawn_root, before_spawn_first = _startup_root(
        before_spawn_root_dir, command_id="command.p3j.before-spawn-first"
    )
    before_intent_root_dir = tmp_path / "before-intent"
    before_intent_root_dir.mkdir()
    before_intent_root = _valid_root(before_intent_root_dir)
    before_intent_lease = LocalOwnerLock(before_intent_root).acquire()
    before_intent_lease.close()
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
    before_intent_command = _runtime_command("command.p3k.before-intent", "START", 0, seconds=120)

    before_intent_crash_script = r"""
import os
import sys
from pathlib import Path

import agent_harness
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
command = RuntimeCommand.model_validate_json(sys.argv[3])
assert checkout not in Path(agent_harness.__file__).resolve().parents
assert Path(sys.prefix).resolve() in Path(agent_harness.__file__).resolve().parents
service = ProductRuntimeCommandService(root, command.runtime_id)
controller = ProductRuntimeProcessController(root, command.runtime_id)
def exit_before_intent(_command, _registration_end):
    assert service.get_command(command.command_id) is None
    head = (
        ProductRuntimeResourceFactory(root, command.runtime_id)
        .open_existing()
        .control.get_head()
    )
    assert head.last_generation == 0
    assert head.owner is None
    assert head.start_command is None and head.stop_command is None
    lease = LocalOwnerLock(root, existing_only=True).acquire()
    lease.close()
    os.write(1, b"BEFORE_INTENT\n")
    os._exit(84)
controller._register = exit_before_intent
controller.start(command)
raise SystemExit("injected parent failure did not exit before intent")
"""
    before_intent_crash = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            before_intent_crash_script,
            str(before_intent_root),
            str(checkout),
            before_intent_command.model_dump_json(),
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert before_intent_crash.returncode == 84, (
        before_intent_crash.stdout,
        before_intent_crash.stderr,
    )
    assert before_intent_crash.stdout == "BEFORE_INTENT\n"
    before_intent_service = ProductRuntimeCommandService(before_intent_root, RUNTIME)
    assert before_intent_service.get_command(before_intent_command.command_id) is None
    before_intent_head = (
        ProductRuntimeResourceFactory(before_intent_root, RUNTIME)
        .open_existing()
        .control.get_head()
    )
    assert before_intent_head.last_generation == 0
    assert before_intent_head.owner is None
    assert before_intent_head.start_command is None
    assert before_intent_head.stop_command is None
    before_intent_lease = LocalOwnerLock(before_intent_root, existing_only=True).acquire()
    before_intent_lease.close()

    before_intent_retry_script = r"""
import json
import sys
from pathlib import Path

import agent_harness
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
command = RuntimeCommand.model_validate_json(sys.argv[3])
assert checkout not in Path(agent_harness.__file__).resolve().parents
assert Path(sys.prefix).resolve() in Path(agent_harness.__file__).resolve().parents
controller = ProductRuntimeProcessController(root, command.runtime_id)
started = controller.start(command)
try:
    assert started.command is not None and started.command.outcome == "SUCCEEDED", (
        started.wait_status,
        started.command,
        started.inspection.head,
    )
    record = ProductRuntimeCommandService(root, command.runtime_id).get_command(
        command.command_id
    )
    assert record is not None and record.outcome == "SUCCEEDED"
    assert record.command.execution_basis == "FIXED_FAKE_V1"
    assert record.command.model_dump(exclude={"execution_basis"}) == command.model_dump(
        exclude={"execution_basis"}
    )
    assert started.inspection.head is not None and started.inspection.head.owner is not None
    assert started.inspection.head.last_generation == 1
    assert started.inspection.head.owner.identity.generation == 1
    assert started.inspection.head.owner.state == "RUNNING"
    print(json.dumps({"generation": 1, "outcome": "SUCCEEDED"}))
finally:
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.kill()
        candidate.process.wait(timeout=5)
"""
    before_intent_retry = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            before_intent_retry_script,
            str(before_intent_root),
            str(checkout),
            before_intent_command.model_dump_json(),
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert before_intent_retry.returncode == 0, (
        before_intent_retry.stdout,
        before_intent_retry.stderr,
    )
    assert json.loads(before_intent_retry.stdout) == {"generation": 1, "outcome": "SUCCEEDED"}

    script = r"""
import asyncio
import atexit
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from importlib.metadata import distribution
from pathlib import Path

import agent_harness
from agent_harness.contracts import GlobalInstructionBundle, RunScope
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

root = Path(sys.argv[1])
checkout = Path(sys.argv[2]).resolve()
first_command_id = sys.argv[3]
crash_mode = sys.argv[4]
package_path = Path(agent_harness.__file__).resolve()
external_root = Path(sys.prefix).resolve()
assert sys.version_info[:3] == (3, 13, 12)
assert external_root in package_path.parents
assert checkout not in package_path.parents
distribution_path = Path(distribution("agent-harness").locate_file("agent_harness")).resolve()
assert external_root in distribution_path.parents

runtime_id = "runtime.local"
service = ProductRuntimeCommandService(root, runtime_id)
first_record = service.get_command(first_command_id)
assert first_record is not None
first = first_record.command
resources = ProductRuntimeResourceFactory(root, runtime_id).open_existing()
build_product_snapshot(
    resources.catalog,
    resources.configuration,
    project_id="project.alpha",
    agent_ids=("agent.fake",),
    global_instructions=GlobalInstructionBundle(
        bundle_id="instructions.p3h", revision=1, text="Offline claim-before-ready fixture."
    ),
    snapshot_id="snapshot.p3h",
    created_at=datetime.now(UTC),
)
runner = resources.bindings[0].runner
async def available_fake_quota(_profile_id):
    observed_at = datetime.now(UTC)
    evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="fixed fake claim-before-ready fixture",
        observed_at=observed_at,
        test_only=True,
    )
    return QuotaReading(
        observation=QuotaObservation(
            availability="AVAILABLE",
            billing="SUBSCRIPTION_INCLUDED",
            observed_at=observed_at,
            quota_evidence=evidence,
            billing_evidence=evidence,
        ),
        max_used_percent=10,
    )
runner._observer = available_fake_quota
task_key = asyncio.run(
    runner.submit(
        task_id="task.p3h.parked",
        goal="Remain parked during the fixed-fake recovery check.",
        acceptance_criteria=("The durable Task and Run remain readable.",),
        snapshot_id="snapshot.p3h",
    )
)
async def park_task():
    with runner._lock(task_key):
        head = await runner._head(task_key)
        return await runner._set_task_state(
            head, "WAITING_FOR_APPROVAL", "Keep this recovery fixture parked."
        )
parked = asyncio.run(park_task())
assert parked.task.state == "WAITING_FOR_APPROVAL"
scope = RunScope(project_id=task_key.project_id, task_id=task_key.task_id, run_id="run.1")
before_task = resources.tasks.get_task(task_key)
before_run = resources.execution.get_run_bundle(scope)
before_workspace = resources.workspace_managers[0].validate_binding(task_key.task_id)
assert before_task is not None and before_task.task.state == "WAITING_FOR_APPROVAL"
assert before_run is not None and before_run.bundle.attempts == ()
assert before_workspace.workspace_path.is_dir()
binding = service.pin_launch_binding(start_command_id=first_command_id)

bootstrap_script = r'''
import json
import os
import sys
from pathlib import Path

from agent_harness.runtime.product_launch_binding import ProductRuntimeLaunchBinding
import agent_harness.runtime.product_startup as product_startup
from agent_harness.runtime.product_startup import ProductRuntimeStartupError, start_product_runtime
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController

root = Path(sys.argv[1])
command_id = sys.argv[2]
crash_mode = sys.argv[4]
binding = ProductRuntimeLaunchBinding(**json.loads(sys.argv[3]))
if crash_mode == "parent-before-spawn":
    service = ProductRuntimeCommandService(root, "runtime.local")
    controller = ProductRuntimeProcessController(root, "runtime.local")
    record = service.get_command(command_id)
    assert record is not None and record.outcome == "PENDING"

    def exit_before_spawn(command, launch_binding, command_end):
        assert command.command_id == command_id
        assert launch_binding == binding
        inspection = controller.inspect(command_id)
        assert inspection.status == "KNOWN"
        assert inspection.command is not None and inspection.command.outcome == "PENDING"
        assert inspection.head is not None and inspection.head.last_generation == 0
        assert inspection.head.owner is None
        assert inspection.head.start_command is None
        assert inspection.process is None
        assert inspection.lock_status == "AVAILABLE"
        os.write(1, b"PRE_SPAWN\n")
        os._exit(87)

    controller._launch = exit_before_spawn
    controller.start(record.command)
    raise SystemExit("injected parent failure did not exit before spawn")
apply_claim = product_startup._apply_claim
def fail_claim(*args, **kwargs):
    if crash_mode == "before-claim":
        resources = args[0]
        head = resources.control.get_head()
        assert head.last_generation == 0
        assert head.owner is None
        assert head.start_command is None
        os._exit(86)
    return apply_claim(*args, **kwargs)
product_startup._apply_claim = fail_claim
def fail_ready(*_args, **_kwargs):
    if crash_mode == "hard-exit":
        resources = _args[0]
        head = resources.control.get_head()
        assert head.owner is not None and head.owner.state == "STARTING"
        assert head.owner.identity.generation == 1
        assert head.start_command is not None
        assert head.start_command.command.command_id == command_id
        os._exit(86)
    raise RuntimeError("injected failure after durable CLAIM_START")
product_startup._apply_ready = fail_ready
try:
    start_product_runtime(
        root,
        "runtime.local",
        command_id,
        expected_launch_binding=binding,
    )
except ProductRuntimeStartupError as error:
    print(json.dumps({"error_type": type(error).__name__, "error": str(error)}))
    raise SystemExit(17)
raise SystemExit("startup unexpectedly returned a generation")
'''
bootstrap = subprocess.run(
    [
        sys.executable,
        "-I",
        "-c",
        bootstrap_script,
        str(root),
        first_command_id,
        json.dumps(asdict(binding)),
        crash_mode,
    ],
    cwd=root.parent,
    env=os.environ.copy(),
    check=False,
    capture_output=True,
    text=True,
    timeout=30,
)
if crash_mode in ("hard-exit", "before-claim", "parent-before-spawn"):
    expected_exit = 87 if crash_mode == "parent-before-spawn" else 86
    assert bootstrap.returncode == expected_exit, (
        bootstrap.returncode,
        bootstrap.stdout,
        bootstrap.stderr,
    )
    assert bootstrap.stdout == ("PRE_SPAWN\n" if crash_mode == "parent-before-spawn" else "")
    bootstrap_report = {"error_type": None, "error": None}
    failed_owner_state = "STARTING" if crash_mode == "hard-exit" else None
    first_start_outcome = "PENDING"
else:
    assert bootstrap.returncode == 17, (bootstrap.returncode, bootstrap.stdout, bootstrap.stderr)
    bootstrap_report = json.loads(bootstrap.stdout)
    assert bootstrap_report["error_type"] == "ProductRuntimeStartupError"
    assert bootstrap_report["error"] == "Product Runtime START bootstrap failed"
    failed_owner_state = "RECOVERY_REQUIRED"
    first_start_outcome = "UNKNOWN"

head_after_failure = resources.control.get_head()
first_record_after_failure = resources.control.get_command(first_command_id)
if crash_mode in ("before-claim", "parent-before-spawn"):
    assert head_after_failure.last_generation == 0
    assert head_after_failure.owner is None
    assert head_after_failure.start_command is None
else:
    assert head_after_failure.owner is not None
    assert head_after_failure.owner.identity.generation == 1
    assert head_after_failure.owner.state == failed_owner_state
    assert head_after_failure.start_command is not None
    assert head_after_failure.start_command.command.command_id == first_command_id
assert first_record_after_failure is not None
assert first_record_after_failure.command.command_id == first_command_id
assert first_record_after_failure.command.execution_basis == "FIXED_FAKE_V1"
assert first_record_after_failure.outcome == first_start_outcome
LocalOwnerLock(root, existing_only=True).acquire().close()
controller = ProductRuntimeProcessController(root, runtime_id)
failed_inspection = controller.inspect(first_command_id)
if crash_mode in ("before-claim", "parent-before-spawn"):
    assert failed_inspection.head.owner is None
    assert failed_inspection.process is None
else:
    assert failed_inspection.head.owner.state == failed_owner_state
    assert failed_inspection.process is not None and failed_inspection.process.status == "ABSENT"
assert failed_inspection.lock_status == "AVAILABLE"

def cleanup():
    try:
        current = controller.inspect()
        owner = None if current.head is None else current.head.owner
        if owner is not None and owner.state == "RUNNING":
            cleanup_stop = RuntimeCommand(
                command_id="command.p3h.cleanup-stop",
                runtime_id=runtime_id,
                actor_ref="user.owner",
                operation="STOP",
                target_generation=owner.identity.generation,
                requested_at=datetime.now(UTC),
                deadline=datetime.now(UTC) + timedelta(seconds=5),
            )
            controller.stop(cleanup_stop)
    except Exception:
        pass
    for candidate in controller._candidates:
        if candidate.process.poll() is None:
            candidate.process.kill()
            candidate.process.wait(timeout=5)
atexit.register(cleanup)

second = RuntimeCommand(
    command_id="command.p3h.recovery",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=60),
)
retry_command = first if crash_mode in ("before-claim", "parent-before-spawn") else second
if retry_command.command_id != first.command_id:
    service.register(second)
recovery_deadline = time.monotonic() + 30
recovered = controller.start(retry_command)
launch_count = len(controller._candidates)
while (
    recovered.command is not None
    and recovered.command.outcome == "PENDING"
    and time.monotonic() < recovery_deadline
):
    recovered = controller.start(retry_command)
    assert len(controller._candidates) == launch_count
assert recovered.command is not None and recovered.command.outcome == "SUCCEEDED", (
    recovered.wait_status,
    recovered.command,
    recovered.inspection.head,
)
assert recovered.command.command.command_id == retry_command.command_id
assert recovered.command.command.execution_basis == "FIXED_FAKE_V1"
assert recovered.inspection.head is not None and recovered.inspection.head.owner is not None
expected_generation = 1 if crash_mode in ("before-claim", "parent-before-spawn") else 2
assert recovered.inspection.head.owner.identity.generation == expected_generation
assert recovered.inspection.head.owner.state == "RUNNING"
task_after_recovery = resources.tasks.get_task(task_key)
run_after_recovery = resources.execution.get_run_bundle(scope)
workspace_after_recovery = resources.workspace_managers[0].validate_binding(task_key.task_id)
assert task_after_recovery == before_task
assert run_after_recovery == before_run
assert workspace_after_recovery == before_workspace
assert run_after_recovery.bundle.attempts == ()
assert resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None

stop = RuntimeCommand(
    command_id="command.p3h.final-stop",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="STOP",
    target_generation=expected_generation,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=20),
)
stopped = controller.stop(stop)
assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
assert stopped.inspection.head is not None and stopped.inspection.head.owner is not None
assert stopped.inspection.head.owner.state == "STOPPED"
assert stopped.inspection.process is not None
assert stopped.inspection.lock_status == "AVAILABLE"
print(json.dumps({
    "package_path": str(package_path),
    "bootstrap_exit_code": bootstrap.returncode,
    "bootstrap_error_type": bootstrap_report["error_type"],
    "bootstrap_error": bootstrap_report["error"],
    "failed_generation": (
        0 if head_after_failure.owner is None else head_after_failure.owner.identity.generation
    ),
    "failed_owner_state": (
        None if head_after_failure.owner is None else head_after_failure.owner.state
    ),
    "first_start_id_retained": (
        None
        if head_after_failure.start_command is None
        else head_after_failure.start_command.command.command_id
    ),
    "first_start_outcome": first_record_after_failure.outcome,
    "owner_lock_released_after_failure": failed_inspection.lock_status == "AVAILABLE",
    "recovered_generation": recovered.inspection.head.owner.identity.generation,
    "recovered_command_id": recovered.command.command.command_id,
    "recovered_owner_state": recovered.inspection.head.owner.state,
    "task_unchanged": task_after_recovery == before_task,
    "task_state": task_after_recovery.task.state,
    "run_unchanged": run_after_recovery == before_run,
    "run_state": run_after_recovery.bundle.run.state,
    "attempts": len(run_after_recovery.bundle.attempts),
    "invocation_absent": (
        resources.invocations.get_invocation_for_attempt(scope, "attempt.1.1") is None
    ),
    "workspace_unchanged": workspace_after_recovery == before_workspace,
    "final_stop_outcome": stopped.command.outcome,
    "final_owner_state": stopped.inspection.head.owner.state,
    "final_process_status": stopped.inspection.process.status,
    "final_owner_lock": stopped.inspection.lock_status,
}))
"""
    smoke = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            script,
            str(root),
            str(checkout),
            first.command_id,
            "handled",
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert smoke.returncode == 0, (
        f"installed bootstrap recovery failed:\n{smoke.stdout}\n{smoke.stderr}"
    )
    report = json.loads(smoke.stdout)
    assert report["bootstrap_exit_code"] == 17
    assert report["bootstrap_error_type"] == "ProductRuntimeStartupError"
    assert report["bootstrap_error"] == "Product Runtime START bootstrap failed"
    assert report["failed_generation"] == 1
    assert report["failed_owner_state"] == "RECOVERY_REQUIRED"
    assert report["first_start_id_retained"] == first.command_id
    assert report["first_start_outcome"] == "UNKNOWN"
    assert report["owner_lock_released_after_failure"] is True
    assert report["recovered_generation"] == 2
    assert report["recovered_owner_state"] == "RUNNING"
    assert report["task_unchanged"] is True
    assert report["run_unchanged"] is True
    assert report["attempts"] == 0
    assert report["invocation_absent"] is True
    assert report["workspace_unchanged"] is True
    assert report["final_stop_outcome"] == "SUCCEEDED"
    assert report["final_owner_state"] == "STOPPED"
    assert report["final_owner_lock"] == "AVAILABLE"

    hard_exit_smoke = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            script,
            str(hard_exit_root),
            str(checkout),
            hard_exit_first.command_id,
            "hard-exit",
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert hard_exit_smoke.returncode == 0, (
        f"installed hard-exit recovery failed:\n{hard_exit_smoke.stdout}\n{hard_exit_smoke.stderr}"
    )
    hard_exit_report = json.loads(hard_exit_smoke.stdout)
    assert hard_exit_report["bootstrap_exit_code"] == 86
    assert hard_exit_report["bootstrap_error_type"] is None
    assert hard_exit_report["failed_generation"] == 1
    assert hard_exit_report["failed_owner_state"] == "STARTING"
    assert hard_exit_report["first_start_id_retained"] == hard_exit_first.command_id
    assert hard_exit_report["first_start_outcome"] == "PENDING"
    assert hard_exit_report["owner_lock_released_after_failure"] is True
    assert hard_exit_report["recovered_generation"] == 2
    assert hard_exit_report["recovered_owner_state"] == "RUNNING"
    assert hard_exit_report["task_unchanged"] is True
    assert hard_exit_report["run_unchanged"] is True
    assert hard_exit_report["attempts"] == 0
    assert hard_exit_report["invocation_absent"] is True
    assert hard_exit_report["workspace_unchanged"] is True
    assert hard_exit_report["final_stop_outcome"] == "SUCCEEDED"
    assert hard_exit_report["final_owner_state"] == "STOPPED"
    assert hard_exit_report["final_owner_lock"] == "AVAILABLE"

    before_claim_smoke = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            script,
            str(before_claim_root),
            str(checkout),
            before_claim_first.command_id,
            "before-claim",
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert before_claim_smoke.returncode == 0, (
        "installed pre-ClaimStart recovery failed:\n"
        f"{before_claim_smoke.stdout}\n{before_claim_smoke.stderr}"
    )
    before_claim_report = json.loads(before_claim_smoke.stdout)
    assert before_claim_report["bootstrap_exit_code"] == 86
    assert before_claim_report["failed_generation"] == 0
    assert before_claim_report["failed_owner_state"] is None
    assert before_claim_report["first_start_id_retained"] is None
    assert before_claim_report["first_start_outcome"] == "PENDING"
    assert before_claim_report["owner_lock_released_after_failure"] is True
    assert before_claim_report["recovered_generation"] == 1
    assert before_claim_report["recovered_command_id"] == before_claim_first.command_id
    assert before_claim_report["recovered_owner_state"] == "RUNNING"
    assert before_claim_report["task_unchanged"] is True
    assert before_claim_report["run_unchanged"] is True
    assert before_claim_report["attempts"] == 0
    assert before_claim_report["invocation_absent"] is True
    assert before_claim_report["workspace_unchanged"] is True
    assert before_claim_report["final_stop_outcome"] == "SUCCEEDED"
    assert before_claim_report["final_owner_state"] == "STOPPED"
    assert before_claim_report["final_owner_lock"] == "AVAILABLE"

    before_spawn_smoke = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            script,
            str(before_spawn_root),
            str(checkout),
            before_spawn_first.command_id,
            "parent-before-spawn",
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert before_spawn_smoke.returncode == 0, (
        "installed pre-spawn recovery failed:\n"
        f"{before_spawn_smoke.stdout}\n{before_spawn_smoke.stderr}"
    )
    before_spawn_report = json.loads(before_spawn_smoke.stdout)
    assert before_spawn_report["bootstrap_exit_code"] == 87
    assert before_spawn_report["failed_generation"] == 0
    assert before_spawn_report["failed_owner_state"] is None
    assert before_spawn_report["first_start_id_retained"] is None
    assert before_spawn_report["first_start_outcome"] == "PENDING"
    assert before_spawn_report["owner_lock_released_after_failure"] is True
    assert before_spawn_report["recovered_generation"] == 1
    assert before_spawn_report["recovered_command_id"] == before_spawn_first.command_id
    assert before_spawn_report["recovered_owner_state"] == "RUNNING"
    assert before_spawn_report["task_unchanged"] is True
    assert before_spawn_report["run_unchanged"] is True
    assert before_spawn_report["attempts"] == 0
    assert before_spawn_report["invocation_absent"] is True
    assert before_spawn_report["workspace_unchanged"] is True
    assert before_spawn_report["final_stop_outcome"] == "SUCCEEDED"
    assert before_spawn_report["final_owner_state"] == "STOPPED"
    assert before_spawn_report["final_owner_lock"] == "AVAILABLE"


@pytest.mark.parametrize(
    ("failure_call", "populated_history"),
    ((1, False), (2, False), (2, True)),
    ids=("first-page", "second-page-empty-history", "second-page-populated-history"),
)
def test_installed_wheel_task_page_failure_fences_recovery_without_data_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_call: int,
    populated_history: bool,
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    root, first = _startup_root(tmp_path, command_id="command.p3.task-page-first")
    from agent_harness.contracts import GlobalInstructionBundle, RunScope
    from agent_harness.core.product_runner import ProductRunner
    from agent_harness.core.product_snapshot import build_product_snapshot

    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id="project.alpha",
        agent_ids=("agent.fake",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.p3-task-page-failure",
            revision=1,
            text="Use the local fake fixture only.",
        ),
        snapshot_id="snapshot.p3-task-page-failure",
        created_at=datetime.now(UTC),
    )
    binding = next(item for item in resources.bindings if item.project_id == "project.alpha")
    task_key = asyncio.run(
        cast(ProductRunner, binding.runner).submit(
            task_id="task.p3-task-page-failure",
            goal="Preserve this Task while recovery is fenced.",
            acceptance_criteria=("The Task and initial Run remain unchanged.",),
            snapshot_id="snapshot.p3-task-page-failure",
        )
    )
    seeded_attempt = None
    seeded_invocation = None
    if failure_call == 2:
        if populated_history:
            from agent_harness.contracts import (
                AttemptRecord,
                ProviderEventBatch,
                ProviderExecutionRequest,
                ProviderExecutionResult,
                StepRecord,
            )
            from agent_harness.providers import FakeProviderAdapter, ProviderAdapterResult
            from agent_harness.state import ExecutionWriteRequest, ProviderInvocationPlan

            scope = RunScope(project_id="project.alpha", task_id=task_key.task_id, run_id="run.1")
            seeded_run = resources.execution.get_run_bundle(scope)
            assert seeded_run is not None
            snapshot = seeded_run.bundle.snapshot
            agent = next(item for item in snapshot.agents if item.agent_id == "agent.fake")
            profile = next(
                item for item in snapshot.profiles if item.profile_id == agent.profile_id
            )
            started_at = seeded_run.bundle.run.created_at
            finished_at = seeded_run.bundle.task.updated_at
            step = StepRecord(
                step_id="step.p3-populated-history",
                scope=scope,
                description="Retained fake provider execution history",
                agent_id=agent.agent_id,
                state="RUNNING",
                created_at=started_at,
                updated_at=started_at,
            )
            step_bundle = seeded_run.bundle.model_copy(update={"steps": (step,)})
            step_receipt = resources.execution.write_run_bundle(
                ExecutionWriteRequest(
                    write_id="write.p3-populated-history-step",
                    bundle=step_bundle,
                    expected_revision=seeded_run.storage_revision,
                )
            )
            seeded_attempt = AttemptRecord(
                attempt_id="attempt.p3-populated-history",
                scope=scope,
                step_id=step.step_id,
                agent_id=agent.agent_id,
                provider_id=agent.provider_id,
                profile_id=profile.profile_id,
                attempt_number=1,
                outcome="RUNNING",
                created_at=started_at,
                updated_at=started_at,
                started_at=started_at,
            )
            running_bundle = step_receipt.stored.bundle.model_copy(
                update={"attempts": (seeded_attempt,)}
            )
            running_receipt = resources.execution.write_run_bundle(
                ExecutionWriteRequest(
                    write_id="write.p3-populated-history-running",
                    bundle=running_bundle,
                    expected_revision=step_receipt.stored.storage_revision,
                )
            )
            plan = ProviderInvocationPlan(
                request=ProviderExecutionRequest(
                    request_id="request.p3-populated-history",
                    snapshot_id=snapshot.snapshot_id,
                    scope=scope,
                    step_id=step.step_id,
                    attempt_id=seeded_attempt.attempt_id,
                    agent_id=agent.agent_id,
                    profile_id=profile.profile_id,
                    provider=FakeProviderAdapter.identity,
                    instructions="Explicit local fake fixture request.",
                    workspace_ref=snapshot.project.workspace_ref,
                    timeout_seconds=30,
                )
            )
            resources.invocations.register_invocation(plan)
            resources.invocations.mark_dispatched(plan.key)
            resources.invocations.record_response(
                plan.key,
                ProviderAdapterResult(
                    exchange=ProviderEventBatch(
                        request=plan.request,
                        result=ProviderExecutionResult(
                            request_id=plan.request.request_id,
                            scope=scope,
                            attempt_id=seeded_attempt.attempt_id,
                            outcome="SUCCEEDED",
                            started_at=started_at,
                            finished_at=finished_at,
                            observed_at=finished_at,
                            process_terminated=True,
                            effects="COMPLETE",
                        ),
                    )
                ),
            )
            seeded_invocation = resources.invocations.get_invocation_for_attempt(
                scope, seeded_attempt.attempt_id
            )
            assert seeded_invocation is not None and seeded_invocation.phase == "RECEIVED"
            assert seeded_invocation.receipt is not None
            retained_result = seeded_invocation.receipt.response.exchange.result
            assert retained_result is not None and retained_result.outcome == "SUCCEEDED"
            step = step.model_copy(
                update={
                    "state": "COMPLETED",
                    "updated_at": finished_at,
                    "finished_at": finished_at,
                }
            )
            seeded_attempt = seeded_attempt.model_copy(
                update={
                    "outcome": "SUCCEEDED",
                    "updated_at": finished_at,
                    "finished_at": finished_at,
                }
            )
            completed_bundle = running_receipt.stored.bundle.model_copy(
                update={
                    "steps": (step,),
                    "attempts": (seeded_attempt,),
                    "run": running_receipt.stored.bundle.run.model_copy(
                        update={"updated_at": finished_at}
                    ),
                }
            )
            resources.execution.write_run_bundle(
                ExecutionWriteRequest(
                    write_id="write.p3-populated-history-completed",
                    bundle=completed_bundle,
                    expected_revision=running_receipt.stored.storage_revision,
                )
            )

        async def seed_remaining_tasks() -> None:
            for index in range(128):
                await cast(ProductRunner, binding.runner).submit(
                    task_id=f"task.p3-task-page-seed-{index:03d}",
                    goal="Keep this seeded Task unchanged during recovery.",
                    acceptance_criteria=("The seeded Task remains unchanged.",),
                    snapshot_id="snapshot.p3-task-page-failure",
                )

        asyncio.run(seed_remaining_tasks())
    scope = RunScope(project_id="project.alpha", task_id=task_key.task_id, run_id="run.1")
    before_task = resources.tasks.get_task(task_key)
    before_run = resources.execution.get_run_bundle(scope)
    assert before_task is not None and before_run is not None
    if populated_history:
        assert seeded_attempt is not None and before_run.bundle.attempts == (seeded_attempt,)
        before_invocation = resources.invocations.get_invocation_for_attempt(
            scope, seeded_attempt.attempt_id
        )
        assert before_invocation == seeded_invocation
    else:
        assert before_run.bundle.attempts == ()
        before_invocation = None
    before_tasks = resources.tasks.list_project_tasks(
        "project.alpha", after=None, page_size=128
    ).items
    if failure_call == 2:
        assert task_key.task_id in {record.task.task_id for record in before_tasks}
    data_store_paths = tuple(
        root / name for name in ("tasks.sqlite", "execution.sqlite", "invocations.sqlite")
    )
    before_data_stores = tuple(path.read_bytes() for path in data_store_paths)
    current_identity = read_current_process_identity
    monkeypatch.setattr(
        product_startup,
        "read_current_process_identity",
        lambda: current_identity().model_copy(update={"pid": 2_147_483_647}),
    )

    def fail_ready(*_args: object) -> None:
        raise RuntimeError("stage recovery-required owner")

    monkeypatch.setattr(product_startup, "_apply_ready", fail_ready)
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, first.command_id)
    owner = resources.control.get_head().owner
    assert owner is not None and owner.state == "RECOVERY_REQUIRED"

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
    marker = tmp_path / "task-page-failure.json"
    script = r"""
import json, os, subprocess, sys
from pathlib import Path
from datetime import UTC, datetime, timedelta
import agent_harness
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

root = Path(sys.argv[1])
runtime_id = "runtime.local"
marker = Path(sys.argv[2])
checkout = Path(sys.argv[3])
failure_call = int(sys.argv[4])
original_popen = subprocess.Popen
bootstrap = r'''import json, os, sys
from pathlib import Path
import agent_harness
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
assert Path(agent_harness.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert not Path(agent_harness.__file__).resolve().is_relative_to(Path(sys.argv[2]).resolve())
marker = Path(sys.argv[1])
original_list_project_tasks = SQLiteTaskStore.list_project_tasks
failure_call = int(sys.argv[3])
page_calls = 0
first_page = None
def fail_on_selected_page(self, project_id, *, after, page_size):
    global page_calls, first_page
    page_calls += 1
    if page_calls == failure_call:
        marker.write_text(
            json.dumps(
                {
                    "injected": True,
                    "pid": os.getpid(),
                    "isolated": sys.flags.isolated == 1,
                    "page_calls": page_calls,
                    "cursor_non_null": after is not None,
                    "first_page_count": None if first_page is None else len(first_page.items),
                    "first_page_has_cursor": (
                        None if first_page is None else first_page.next_cursor is not None
                    ),
                }
            ),
            encoding="utf-8",
        )
        raise RuntimeError("injected Task-page scan failure")
    result = original_list_project_tasks(self, project_id, after=after, page_size=page_size)
    if page_calls == 1:
        first_page = result
    return result
SQLiteTaskStore.list_project_tasks = fail_on_selected_page
sys.argv = ["product_owner_process", *sys.argv[4:]]
from agent_harness.runtime.product_owner_process import main
raise SystemExit(main())
'''
def wrapped_popen(args, *pargs, **kwargs):
    marker.with_suffix(".launch").write_text(
        json.dumps({"argv": repr(args), "empty_env": kwargs.get("env") == {}}),
        encoding="utf-8",
    )
    owner_module = "agent_harness.runtime.product_owner_process"
    if (
        isinstance(args, (list, tuple))
        and len(args) > 3
        and list(args[1:4]) == ["-I", "-m", owner_module]
    ):
        args = [
            sys.executable,
            "-I",
            "-c",
            bootstrap,
            str(marker),
            str(checkout),
            str(failure_call),
            *args[4:],
        ]
    return original_popen(args, *pargs, **kwargs)
subprocess.Popen = wrapped_popen
command = RuntimeCommand(
    command_id="command.p3.task-page-retry",
    runtime_id=runtime_id,
    actor_ref="user.owner",
    operation="START",
    target_generation=1,
    requested_at=datetime.now(UTC),
    deadline=datetime.now(UTC) + timedelta(seconds=20),
)
controller = ProductRuntimeProcessController(root, runtime_id)
controller.start(command)
subprocess.Popen = original_popen
inspection = controller.inspect(command.command_id)
print(
    json.dumps(
        {
            "owner_state": inspection.head.owner.state,
            "process_status": inspection.process.status,
            "lock_status": inspection.lock_status,
            "command_outcome": inspection.command.outcome,
        }
    )
)
"""
    result = subprocess.run(
        [
            str(external_python),
            "-I",
            "-c",
            script,
            str(root),
            str(marker),
            str(checkout),
            str(failure_call),
        ],
        cwd=tmp_path,
        env={},
        check=False,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    report = json.loads(result.stdout)
    assert marker.exists(), (report, result.stderr)
    injection = json.loads(marker.read_text(encoding="utf-8"))
    assert injection["injected"] is True
    assert injection["page_calls"] == failure_call
    assert injection["cursor_non_null"] is (failure_call == 2)
    if failure_call == 2:
        assert injection["first_page_count"] == 128
        assert injection["first_page_has_cursor"] is True
    launch = json.loads(marker.with_suffix(".launch").read_text(encoding="utf-8"))
    assert launch["empty_env"] is True
    assert injection["isolated"] is True
    assert report == {
        "owner_state": "RECOVERY_REQUIRED",
        "process_status": "ABSENT",
        "lock_status": "AVAILABLE",
        "command_outcome": "PENDING",
    }
    assert (
        resources.tasks.list_project_tasks("project.alpha", after=None, page_size=128).items
        == before_tasks
    )
    assert resources.tasks.get_task(task_key) == before_task
    after_run = resources.execution.get_run_bundle(scope)
    assert after_run == before_run
    assert after_run is not None
    if populated_history:
        assert seeded_attempt is not None and after_run.bundle.attempts == (seeded_attempt,)
        assert (
            resources.invocations.get_invocation_for_attempt(scope, seeded_attempt.attempt_id)
            == before_invocation
        )
    else:
        assert after_run.bundle.attempts == ()
    assert tuple(path.read_bytes() for path in data_store_paths) == before_data_stores


@pytest.mark.skipif(
    not USER_MANAGER_AVAILABLE or not PIDFD_OPEN_AVAILABLE or not MANAGER_CONTEXT_AVAILABLE,
    reason="requires a real user systemd manager and pidfd support",
)
def test_installed_wheel_systemd_fake_owner_stop_drains_successful_reviewer_before_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = Path(__file__).resolve().parents[2]
    package_path = Path(agent_harness.__file__).resolve()
    if package_path.is_relative_to(checkout / "src"):
        pytest.skip("requires the source-external installed wheel")
    assert package_path.is_relative_to(Path(sys.prefix).resolve())
    assert not any(str(checkout / "src") in entry for entry in sys.path)

    from test_product_runtime_resource_factory import _manifest, _write_provider_runtime_config

    from agent_harness.contracts import (
        AgentDefinition,
        ArtifactReference,
        GlobalInstructionBundle,
    )
    from agent_harness.contracts.reviewer_artifacts import (
        ReviewerReportDocument,
        ReviewRequestDocument,
        decode_document,
    )
    from agent_harness.core.developer_tools import DeveloperToolPolicy
    from agent_harness.core.product_snapshot import build_product_snapshot
    from agent_harness.core.workspace_files import WorkspaceFilePolicy
    from agent_harness.providers.codex.launch import list_profile_units
    from agent_harness.roles.developer import developer_role
    from agent_harness.roles.reviewer_tester import reviewer_tester_role
    from agent_harness.state import read_verified_artifact
    from agent_harness.state.product_catalog import CatalogAgent, CatalogRole
    from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

    fixture_role = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role)
    LocalOwnerLock(root).acquire().close()
    (root / "developer-tool-bindings").mkdir(mode=0o700)
    support_binary = tmp_path / "fake-owner-python"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    copied_tools = tmp_path / "systemd-tools"
    copied_tools.mkdir(mode=0o700)
    binaries = {}
    for name in ("systemd-run", "systemctl", "busctl", "env"):
        source = shutil.which(name)
        assert source is not None
        source_path = Path(source).resolve(strict=True)
        destination = copied_tools / name
        shutil.copyfile(source_path, destination)
        destination.chmod(source_path.stat().st_mode & 0o777)
        binaries[name] = str(destination)
    fake_codex = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(fake_codex, reviewer_approve_drain_test=True)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    for role in (developer_role(), reviewer_tester_role()):
        catalog.put_role(CatalogRole(role=role, status="PRODUCT"), None)
        catalog.approve_role(
            role.role_id, 1, actor="user.owner", at=datetime.now(UTC), expected_events=0
        )
    _, profiles_root = _configure_codex_capsule(
        root,
        role_id="role.developer",
        codex_binary=str(fake_codex),
        support_binary=str(support_binary),
        systemd_run_binary=binaries["systemd-run"],
        systemctl_binary=binaries["systemctl"],
        busctl_binary=binaries["busctl"],
        env_binary=binaries["env"],
        runtime_directory=f"/run/user/{os.getuid()}",
        cgroup_root_path="/sys/fs/cgroup",
    )
    _manifest(root, role_id="role.developer")
    reviewer_profile = "profile.codex"
    profile_root = profiles_root / reviewer_profile
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id="agent.codex.reviewer",
                revision=1,
                name="Offline Reviewer",
                role_id="role.reviewer_tester",
                role_revision=1,
                provider_id="provider.codex",
                profile_id=reviewer_profile,
            ),
            status="PRODUCT",
        ),
        None,
    )
    seed_eligible(profiles_root, reviewer_profile)
    project_id = "project.alpha"
    snapshot_id = "snapshot.installed-reviewer-drain"
    policy = DeveloperToolPolicy(
        project_id=project_id, snapshot_id=snapshot_id, files=WorkspaceFilePolicy()
    )
    settings = json.loads((root / "product-provider-runtime.json").read_text("ascii"))
    settings["settings"]["developer_policies"] = [json.loads(policy.policy_json)]
    provider_digest = _write_provider_runtime_config(root, settings)
    from agent_harness.state import SQLiteConfigurationStore

    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    for project in ("project.alpha", "project.beta"):
        previous = configuration.get_latest_project(project)
        assert previous is not None
        configuration.save_project_revision(
            previous.model_copy(
                update={
                    "config_revision": previous.config_revision + 1,
                    "enabled_role_ids": ("role.developer",),
                    "enabled_agent_ids": ("agent.codex",),
                }
            ),
            previous.config_revision,
        )
    resources = ProductRuntimeResourceFactory(
        root,
        RUNTIME,
        expected_provider_runtime_digest=provider_digest,
        allow_queue_only_agent_bindings=True,
    ).open_existing()
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex", "agent.codex.reviewer"),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.reviewer-drain", revision=1, text="Use the fixed offline fixture."
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
        developer_tool_policy=policy,
    )
    controller = ProductRuntimeProcessController(
        root, RUNTIME, _offline_composition=ProductSystemdFakeComposition()
    )
    bootstrap = """from agent_harness.runtime import product_generation
from agent_harness.runtime.product_systemd_fake_composition import ProductSystemdFakeComposition
original = product_generation._owner_developer_control_settings
def controls(composition, resources):
    if type(composition) is ProductSystemdFakeComposition:
        return product_generation._product_resource_developer_control_settings(resources)
    return original(composition, resources)
product_generation._owner_developer_control_settings = controls
import sys
sys.argv = ["product_systemd_test_owner_process", *sys.argv[1:]]
from agent_harness.runtime.product_systemd_test_owner_process import main
raise SystemExit(main())
"""
    popen = subprocess.Popen

    def owner_popen(args: Any, *pargs: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        if isinstance(args, (list, tuple)) and list(args[1:4]) == [
            "-I",
            "-m",
            "agent_harness.runtime.product_systemd_test_owner_process",
        ]:
            args = [args[0], "-I", "-c", bootstrap, *args[4:]]
        return popen(args, *pargs, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", owner_popen)
    home = profile_root / "codex"
    ready = home / ".agent-harness-offline-reviewer-ready"
    interrupt = home / ".agent-harness-offline-reviewer-interrupt-seen"
    release = home / ".agent-harness-offline-reviewer-release"

    def wait_until(predicate: Any, label: str, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        pytest.fail(f"timed out waiting for {label}")

    try:
        started = controller.start(
            _runtime_command("command.reviewer-drain.start", "START", 0, seconds=60)
        )
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        runner = next(b.runner for b in resources.bindings if b.project_id == project_id)
        key = asyncio.run(
            runner.submit(
                task_id="task.reviewer-drain",
                goal="Complete the offline fixture.",
                acceptance_criteria=("Return a fixture result.",),
                snapshot_id=snapshot_id,
            )
        )
        wait_until(ready.exists, "reviewer ready")
        marker = ready.read_text("ascii")
        pid, thread_id, turn_id = marker.strip().split(":")
        assert (
            int(pid) > 0
            and thread_id == "thr-offline-fixture"
            and turn_id == "turn-offline-fixture"
        )
        provider_settings = resources.provider_runtime_observation.settings
        assert provider_settings is not None
        assert asyncio.run(list_profile_units(provider_settings.scope, reviewer_profile))
        head = resources.tasks.get_task(key)
        assert head is not None and head.current_run is not None
        scope = head.current_run
        stored = resources.execution.get_run_bundle(scope)
        assert stored is not None and len(stored.bundle.attempts) == 2
        attempt = stored.bundle.attempts[1]
        invocation = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
        assert (
            invocation is not None
            and invocation.phase == "DISPATCHED"
            and invocation.receipt is None
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                controller.stop,
                _runtime_command("command.reviewer-drain.stop", "STOP", 1, seconds=60),
            )
            try:
                wait_until(interrupt.exists, "reviewer interrupt", timeout=8)
                assert interrupt.read_text("ascii") == marker
                inspection = controller.inspect("command.reviewer-drain.stop")
                assert inspection.head is not None and inspection.head.owner is not None
                assert inspection.head.owner.state == "STOPPING"
                assert inspection.command is not None and inspection.command.outcome == "PENDING"
                assert inspection.lock_status == "CONTENDED" and not future.done()
                assert inspection.process is not None and inspection.process.status == "MATCH"
                assert asyncio.run(list_profile_units(provider_settings.scope, reviewer_profile))
                assert not release.exists()
            finally:
                release.write_bytes(b"released\n")
            stopped = future.result(timeout=60)
        assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
        assert stopped.inspection.head is not None and stopped.inspection.head.owner is not None
        assert stopped.inspection.head.owner.state == "STOPPED"
        assert stopped.child_exit_code == 0 and stopped.inspection.lock_status == "AVAILABLE"
        assert asyncio.run(list_profile_units(provider_settings.scope, reviewer_profile)) == ()
        stored = resources.execution.get_run_bundle(scope)
        assert stored is not None
        bundle = stored.bundle
        assert len(bundle.attempts) == len(bundle.steps) == 2
        assert [item.state for item in bundle.steps] == ["COMPLETED", "COMPLETED"]
        assert all(item.outcome == "SUCCEEDED" for item in bundle.attempts)
        retained = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
        assert (
            retained is not None and retained.phase == "RECEIVED" and retained.receipt is not None
        )
        result = retained.receipt.response.exchange.result
        assert result is not None and result.outcome == "SUCCEEDED" and result.process_terminated
        assert result.attempt_id == attempt.attempt_id and result.scope == scope
        messages = [
            event.payload.message
            for event in retained.receipt.response.exchange.events
            if event.payload.kind == "PROGRESS"
        ]
        assert any(
            json.loads(message).get("verdict") == "APPROVE"
            for message in messages
            if message.startswith("{")
        )
        first_invocation = resources.invocations.get_invocation_for_attempt(
            scope, bundle.attempts[0].attempt_id
        )
        task_uses = [
            record.intent.process_use_id
            for record in resources.invocations.list_process_uses(RUNTIME, 1, limit=32).records
            if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
        ]
        assert len(task_uses) == 2
        assert not any(
            item.artifact_id.startswith(
                ("artifact.reviewer_report.", "artifact.handoff.to_developer.")
            )
            for item in bundle.artifacts
        )
        head = resources.tasks.get_task(key)
        assert head is not None and head.task.state == "RUNNING" and head.review is None
        assert not any(
            ref.artifact_id.startswith("artifact.reviewer_report.")
            for ref in head.task.validation_artifact_refs
        )
        restarted = controller.start(
            _runtime_command("command.reviewer-drain.restart", "START", 1, seconds=60)
        )
        assert restarted.command is not None and restarted.command.outcome == "SUCCEEDED"
        assert restarted.inspection.head is not None and restarted.inspection.head.owner is not None
        assert restarted.inspection.head.owner.identity.generation == 2
        wait_until(
            lambda: (
                (record := resources.tasks.get_task(key)) is not None
                and record.task.state == "WAITING_FOR_APPROVAL"
            ),
            "review projection",
        )
        after = resources.execution.get_run_bundle(scope)
        head = resources.tasks.get_task(key)
        assert after is not None and head is not None and head.review is None
        assert after.bundle.attempts == bundle.attempts and after.bundle.steps == bundle.steps
        assert (
            resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id) == retained
        )
        assert (
            sum(a.artifact_id == "artifact.reviewer_report.1" for a in after.bundle.artifacts) == 1
        )
        assert (
            sum(
                a.artifact_id == "artifact.reviewer_report.1"
                for a in head.task.validation_artifact_refs
            )
            == 1
        )

        def document(artifact_id: str) -> bytes:
            return read_verified_artifact(
                ArtifactReference(artifact_id=artifact_id, scope=scope),
                resources.execution,
                resources.artifacts,
            )

        request = decode_document(ReviewRequestDocument, document("artifact.review_request.1"))
        report = decode_document(ReviewerReportDocument, document("artifact.reviewer_report.1"))
        assert report.verdict == "APPROVE" and report.result == request.result
        assert report.request_artifact_id == "artifact.review_request.1"
        assert report.request_sha256 == next(
            a.content_sha256
            for a in after.bundle.artifacts
            if a.artifact_id == "artifact.review_request.1"
        )
        assert (
            report.reviewer_step_id == bundle.steps[1].step_id
            and report.reviewer_attempt_id == attempt.attempt_id
        )
        assert asyncio.run(runner.run(key)).status == "WAITING_FOR_APPROVAL"
        assert resources.execution.get_run_bundle(scope) == after
        assert resources.tasks.get_task(key) == head
        assert (
            resources.invocations.get_invocation_for_attempt(scope, bundle.attempts[0].attempt_id)
            == first_invocation
        )
        generation_two_uses = resources.invocations.list_process_uses(RUNTIME, 2, limit=32)
        assert not [
            record
            for record in generation_two_uses.records
            if json.loads(record.intent.intent_payload)["purpose"] == "TASK_ATTEMPT"
        ]
        final = controller.stop(
            _runtime_command("command.reviewer-drain.final-stop", "STOP", 2, seconds=60)
        )
        assert final.command is not None and final.command.outcome == "SUCCEEDED"
    finally:
        release.write_bytes(b"released\n")
        for candidate in controller._candidates:
            if candidate.process.poll() is None:
                candidate.process.terminate()
                candidate.process.wait(timeout=10)
        for generation in (1, 2):
            page = resources.invocations.list_process_uses(RUNTIME, generation, limit=32)
            for record in page.records:
                subprocess.run(
                    [binaries["systemctl"], "--user", "stop", record.intent.unit_name],
                    env={"PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"},
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
