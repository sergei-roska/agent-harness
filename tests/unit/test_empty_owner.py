from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import NoReturn

import pytest

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime import (
    EmptyOwnerCommandResult,
    EmptyOwnerController,
    EmptyOwnerInvalidInput,
    EmptyOwnerPathError,
    EmptyOwnerSpawnError,
    EmptyOwnerStorageError,
    LocalOwnerLock,
    ProcessObservation,
    empty_owner,
    observe_process,
    read_current_process_identity,
)
from agent_harness.runtime.empty_owner import (
    _expire_bound_start,
    _owner_transition_guard,
    _run_owner,
)
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    ClaimStart,
    RegisterCommand,
    RejectCommand,
    RuntimeControlHead,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)


def _cleanup_controllers(controllers: list[EmptyOwnerController]) -> None:
    if not controllers:
        return
    try:
        head = controllers[0].inspect().head
        if head.owner is not None and head.owner.state not in ("STOPPED", "FAILED"):
            controllers[0].stop(
                _command("command.test.cleanup", "STOP", head.owner.identity.generation)
            )
    except Exception:
        for controller in controllers:
            for child in controller._children:
                if child.poll() is None:
                    child.send_signal(signal.SIGTERM)
    for controller in controllers:
        for child in controller._children:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)


def _journal_starting_owner(
    controller: EmptyOwnerController, process: LocalProcessIdentity
) -> RuntimeOwnerIdentity:
    command = _command("command.prior.start", "START", 0)
    controller._mutate(RegisterCommand(command=command), time.monotonic() + 1)
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="d" * 64)
    controller._mutate(
        ClaimStart(
            command_id=command.command_id,
            owner_identity=identity,
            process_identity=process,
        ),
        time.monotonic() + 1,
    )
    return identity


def _command(command_id: str, operation: str, generation: int) -> RuntimeCommand:
    requested = datetime.now(UTC)
    return RuntimeCommand.model_validate(
        {
            "command_id": command_id,
            "runtime_id": "runtime.test",
            "actor_ref": "actor.test",
            "operation": operation,
            "target_generation": generation,
            "requested_at": requested,
            "deadline": requested + timedelta(seconds=20),
        }
    )


def test_start_stop_and_clean_restart(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")

    started = controller.start(_command("command.start.one", "START", 0))

    assert started.command.outcome == "SUCCEEDED"
    assert started.command.runtime_state == "RUNNING"
    assert started.spawned_candidate is True
    stopped = controller.stop(_command("command.stop.one", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"
    assert stopped.command.runtime_state == "STOPPED"
    restarted = controller.start(_command("command.start.two", "START", 1))
    assert restarted.command.outcome == "SUCCEEDED"
    assert restarted.command.acknowledged_by is not None
    assert restarted.command.acknowledged_by.generation == 2
    controller.stop(_command("command.stop.two", "STOP", 2))


def test_expired_stop_is_rejected_without_changing_running_owner(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    started = controller.start(_command("command.expired.stop.start", "START", 0))
    assert started.command.outcome == "SUCCEEDED"
    requested = datetime.now(UTC) - timedelta(seconds=2)
    expired_stop = RuntimeCommand(
        command_id="command.expired.stop",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="STOP",
        target_generation=1,
        requested_at=requested,
        deadline=requested + timedelta(seconds=1),
    )

    result = controller.stop(expired_stop)

    assert result.command.outcome == "REJECTED"
    assert result.inspection.head.owner is not None
    assert result.inspection.head.owner.state == "RUNNING"
    controller.stop(_command("command.expired.stop.cleanup", "STOP", 1))


def test_final_sample_resolves_completion_after_wait_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    monkeypatch.setattr(empty_owner, "_COMMAND_SECONDS", 0.0)
    original_final = controller._final_result

    def complete_before_final(
        request: RuntimeCommand,
        registration: RuntimeControlReceipt,
        spawned: bool,
    ) -> EmptyOwnerCommandResult:
        current = controller._read_command(request.command_id)
        if current is not None and current.outcome == "PENDING":
            controller._mutate(
                RejectCommand(
                    command_id=request.command_id,
                    reason="test completion before final sample",
                ),
                time.monotonic() + 1,
            )
        return original_final(request, registration, spawned)

    monkeypatch.setattr(controller, "_final_result", complete_before_final)
    result = controller.start(_command("command.final.resolved", "START", 0))

    assert result.command.outcome == "REJECTED"
    assert result.wait_status == "RESOLVED"
    assert result.spawned_candidate is False


def test_final_sample_returns_fresh_pending_as_timed_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    monkeypatch.setattr(empty_owner, "_COMMAND_SECONDS", 0.0)

    result = controller.start(_command("command.final.pending", "START", 0))

    assert result.command.outcome == "PENDING"
    assert result.wait_status == "TIMED_OUT"
    assert result.spawned_candidate is False


def test_failed_final_command_read_is_a_typed_storage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    monkeypatch.setattr(empty_owner, "_COMMAND_SECONDS", 0.0)
    original_get_command = controller._store.get_command
    calls = 0

    def fail_on_final_read(command_id: str) -> RuntimeCommandRecord | None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StorageUnavailable("injected final read failure")
        return original_get_command(command_id)

    monkeypatch.setattr(controller._store, "get_command", fail_on_final_read)
    with pytest.raises(EmptyOwnerStorageError):
        controller.start(_command("command.final.error", "START", 0))


def test_same_command_concurrent_starts_do_not_reject_winner(tmp_path: Path) -> None:
    command = _command("command.concurrent", "START", 0)
    barrier = Barrier(2)
    controllers: list[EmptyOwnerController] = []

    def start() -> str:
        controller = EmptyOwnerController(tmp_path, "runtime.test")
        controllers.append(controller)
        barrier.wait()
        return controller.start(command).command.outcome

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: start(), range(2)))

        assert "SUCCEEDED" in outcomes
        assert all(value in ("SUCCEEDED", "PENDING") for value in outcomes)
        head = EmptyOwnerController(tmp_path, "runtime.test").inspect().head
        assert head.last_generation == 1
    finally:
        _cleanup_controllers(controllers)


def test_different_command_contention_allocates_only_one_generation(tmp_path: Path) -> None:
    barrier = Barrier(2)
    controllers: list[EmptyOwnerController] = []

    def start(command_id: str) -> str:
        controller = EmptyOwnerController(tmp_path, "runtime.test")
        controllers.append(controller)
        barrier.wait()
        return controller.start(_command(command_id, "START", 0)).command.outcome

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(start, f"command.concurrent.{index}") for index in range(2)]
            outcomes = [future.result() for future in futures]

        assert outcomes.count("SUCCEEDED") == 1
        assert sorted(outcomes) == ["REJECTED", "SUCCEEDED"]
        controller = EmptyOwnerController(tmp_path, "runtime.test")
        assert controller.inspect().head.last_generation == 1
        succeeded = [controller._read_command(f"command.concurrent.{index}") for index in range(2)]
        assert sum(item is not None and item.outcome == "SUCCEEDED" for item in succeeded) == 1
    finally:
        _cleanup_controllers(controllers)


def test_expired_start_is_registered_as_rejected_without_spawn(tmp_path: Path) -> None:
    requested = datetime.now(UTC) - timedelta(seconds=2)
    command = RuntimeCommand.model_validate(
        {
            "command_id": "command.expired",
            "runtime_id": "runtime.test",
            "actor_ref": "actor.test",
            "operation": "START",
            "target_generation": 0,
            "requested_at": requested,
            "deadline": requested + timedelta(seconds=1),
        }
    )

    result = EmptyOwnerController(tmp_path, "runtime.test").start(command)

    assert result.command.outcome == "REJECTED"
    assert result.spawned_candidate is False


def test_invalid_root_and_command_are_refused(tmp_path: Path) -> None:
    unsafe = tmp_path / "unsafe"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    with pytest.raises(EmptyOwnerPathError):
        EmptyOwnerController(unsafe, "runtime.test")

    root = tmp_path / "valid"
    root.mkdir()
    with pytest.raises(EmptyOwnerInvalidInput):
        EmptyOwnerController(root, "runtime.test").start(
            _command("command.wrong.operation", "STOP", 1)
        )


def test_constructor_translates_root_disappearance_after_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "disappearing-root"
    root.mkdir(mode=0o700)

    def validate_then_remove(path: Path) -> None:
        assert path == root
        root.rmdir()

    monkeypatch.setattr(empty_owner, "_validate_root", validate_then_remove)

    with pytest.raises(EmptyOwnerPathError) as raised:
        EmptyOwnerController(root, "runtime.test")

    assert isinstance(raised.value.__cause__, FileNotFoundError)


def test_controller_rejects_root_permission_or_identity_changes(tmp_path: Path) -> None:
    permission_root = tmp_path / "permission-root"
    permission_root.mkdir(mode=0o700)
    permission_controller = EmptyOwnerController(permission_root, "runtime.test")
    permission_root.chmod(0o777)
    with pytest.raises(EmptyOwnerPathError):
        permission_controller.inspect()

    identity_root = tmp_path / "identity-root"
    identity_root.mkdir(mode=0o700)
    identity_controller = EmptyOwnerController(identity_root, "runtime.test")
    identity_root.rename(tmp_path / "identity-root.original")
    identity_root.mkdir(mode=0o700)
    with pytest.raises(EmptyOwnerPathError):
        identity_controller.start(_command("command.changed.root", "START", 0))
    assert not (identity_root / "runtime-control.sqlite").exists()


def test_spawn_refusal_preserves_registered_pending_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")

    def reject_spawn(*args: object, **kwargs: object) -> NoReturn:
        raise OSError("spawn denied")

    monkeypatch.setattr(subprocess, "Popen", reject_spawn)
    with pytest.raises(EmptyOwnerSpawnError):
        controller.start(_command("command.spawn.refused", "START", 0))

    command = controller._read_command("command.spawn.refused")
    assert command is not None and command.outcome == "PENDING"


def test_post_registration_head_failure_uses_public_storage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    original_get_head = controller._store.get_head
    calls = 0

    def fail_after_registration() -> RuntimeControlHead:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StorageUnavailable("injected unavailable read")
        return original_get_head()

    monkeypatch.setattr(controller._store, "get_head", fail_after_registration)
    with pytest.raises(EmptyOwnerStorageError):
        controller.start(_command("command.read.error", "START", 0))


def test_unsupported_python_minor_refuses_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    monkeypatch.setattr(sys, "version_info", (3, 12, 0))
    with pytest.raises(EmptyOwnerSpawnError):
        controller.start(_command("command.python.minor", "START", 0))


def test_stop_registered_before_owner_claim_is_seen_before_ready(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    stop = _command("command.early.stop", "STOP", 1)
    controller._mutate(RegisterCommand(command=stop), time.monotonic() + 1)

    start = controller.start(_command("command.early.start", "START", 0))

    assert start.command.outcome == "FAILED"
    # BEGIN_STOP records the START outcome while the owner is still STOPPING; the STOP
    # outcome and owner STOPPED commit together at CONFIRM_STOP. Wait for that durable
    # outcome, then sample a fresh inspection instead of the non-atomic result sample.
    stopped = controller._read_command("command.early.stop")
    wait_end = time.monotonic() + 5
    while stopped is not None and stopped.outcome == "PENDING" and time.monotonic() < wait_end:
        time.sleep(0.01)
        stopped = controller._read_command("command.early.stop")
    assert stopped is not None and stopped.outcome == "SUCCEEDED"
    final_inspection = controller.inspect()
    assert final_inspection.head.owner is not None
    assert final_inspection.head.owner.state == "STOPPED"


def test_stop_beyond_first_discovery_page_is_eventually_seen(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    for index in range(64):
        filler = _command(f"command.filler.{index}", "START", 0)
        controller._mutate(RegisterCommand(command=filler), time.monotonic() + 1)
    stop = _command("command.tail.stop", "STOP", 1)
    controller._mutate(RegisterCommand(command=stop), time.monotonic() + 1)

    started = controller.start(_command("command.tail.start", "START", 0))

    assert started.command.outcome == "SUCCEEDED"
    stopped = controller._read_command("command.tail.stop")
    wait_end = time.monotonic() + 5
    while stopped is not None and stopped.outcome == "PENDING" and time.monotonic() < wait_end:
        time.sleep(0.01)
        stopped = controller._read_command("command.tail.stop")
    assert stopped is not None and stopped.outcome == "SUCCEEDED"
    final_inspection = controller.inspect()
    assert final_inspection.head.owner is not None
    assert final_inspection.head.owner.state == "STOPPED"


def test_owner_retry_rechecks_signal_and_lease_before_reapply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    start = _command("command.guard.start", "START", 0)
    controller._mutate(RegisterCommand(command=start), time.monotonic() + 1)
    command_identity = read_current_process_identity()
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="c" * 64)
    original_apply = controller._store.apply
    applied_other_write = False

    def conflict_once(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        nonlocal applied_other_write
        if not applied_other_write:
            applied_other_write = True
            other = _command("command.guard.other", "START", 0)
            head = controller._store.get_head()
            original_apply(
                RuntimeControlWriteRequest(
                    write_id="write.guard.other",
                    runtime_id="runtime.test",
                    expected_revision=head.revision,
                    operation=RegisterCommand(command=other),
                )
            )
            raise RuntimeControlStoreConflict("expected Runtime control revision is stale")
        return original_apply(request)

    monkeypatch.setattr(controller._store, "apply", conflict_once)

    def signal_pending() -> bool:
        return applied_other_write

    operation = ClaimStart(
        command_id=start.command_id,
        owner_identity=identity,
        process_identity=command_identity,
    )
    with LocalOwnerLock(tmp_path) as lease:
        with pytest.raises(EmptyOwnerStorageError):
            controller._mutate(
                operation,
                time.monotonic() + 1,
                before_apply=_owner_transition_guard(controller, lease, operation, signal_pending),
            )

    assert controller._store.get_receipt("write.guard.other") is not None
    assert controller._store.get_head().owner is None


def test_expired_bound_start_becomes_unknown_for_exact_owner(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    requested = datetime.now(UTC)
    start = RuntimeCommand(
        command_id="command.bound.expiry",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="START",
        target_generation=0,
        requested_at=requested,
        deadline=requested + timedelta(milliseconds=150),
    )
    controller._mutate(RegisterCommand(command=start), time.monotonic() + 1)
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="e" * 64)
    controller._mutate(
        ClaimStart(
            command_id=start.command_id,
            owner_identity=identity,
            process_identity=read_current_process_identity(),
        ),
        time.monotonic() + 1,
    )

    time.sleep(0.16)
    with LocalOwnerLock(tmp_path) as lease:
        _expire_bound_start(controller, lease, start.command_id, identity, lambda: False)

    head = controller.inspect().head
    command = controller._read_command(start.command_id)
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert command is not None and command.outcome == "UNKNOWN"
    assert command.runtime_state != "RUNNING"


@pytest.mark.parametrize(
    (
        "transition",
        "phase",
        "exit_code",
        "expected_owner_state",
        "expected_start_outcome",
        "receipt_count",
    ),
    [
        ("CLAIM_START", "before", 81, None, "PENDING", 0),
        ("CLAIM_START", "after", 82, "STARTING", "PENDING", 1),
        ("READY", "before", 81, "STARTING", "PENDING", 1),
        ("READY", "after", 82, "RUNNING", "SUCCEEDED", 2),
    ],
)
def test_process_crash_boundaries_reopen_exact_receipts(
    tmp_path: Path,
    transition: str,
    phase: str,
    exit_code: int,
    expected_owner_state: str | None,
    expected_start_outcome: str,
    receipt_count: int,
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    start = _command("command.crash.boundary", "START", 0)
    controller._mutate(RegisterCommand(command=start), time.monotonic() + 1)
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    receipt_log = tmp_path / "receipts.txt"
    completed = subprocess.run(
        [
            sys.executable,
            str(helper),
            "crash-at",
            str(tmp_path),
            "runtime.test",
            start.command_id,
            transition,
            phase,
            str(receipt_log),
        ],
        check=False,
        close_fds=True,
        capture_output=True,
        timeout=10,
    )

    assert completed.returncode == exit_code, completed.stderr
    reopened = EmptyOwnerController(tmp_path, "runtime.test")
    head = reopened.inspect().head
    assert (head.owner.state if head.owner is not None else None) == expected_owner_state
    command = reopened._read_command(start.command_id)
    assert command is not None and command.outcome == expected_start_outcome
    receipt_ids = (
        receipt_log.read_text(encoding="ascii").splitlines() if receipt_log.exists() else []
    )
    assert len(receipt_ids) == receipt_count
    for receipt_id in receipt_ids:
        assert reopened._store.get_receipt(receipt_id) is not None


@pytest.mark.parametrize(
    ("transition", "phase", "exit_code", "owner_state", "stop_outcome", "receipt_count"),
    [
        ("BEGIN_STOP", "before", 81, "RUNNING", "PENDING", 0),
        ("BEGIN_STOP", "after", 82, "STOPPING", "PENDING", 1),
        ("CONFIRM_STOP", "before", 81, "STOPPING", "PENDING", 1),
    ],
)
def test_stop_crash_boundaries_preserve_lease_order_and_receipts(
    tmp_path: Path,
    transition: str,
    phase: str,
    exit_code: int,
    owner_state: str,
    stop_outcome: str,
    receipt_count: int,
) -> None:
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    receipt_log = tmp_path / "stop-receipts.txt"
    completed = subprocess.run(
        [
            sys.executable,
            str(helper),
            "stop-boundary",
            str(tmp_path),
            "runtime.test",
            "command.stop.boundary",
            transition,
            phase,
            str(receipt_log),
            str(tmp_path / "ready"),
            str(tmp_path / "release"),
        ],
        check=False,
        close_fds=True,
        capture_output=True,
        timeout=10,
    )

    assert completed.returncode == exit_code, completed.stderr
    reopened = EmptyOwnerController(tmp_path, "runtime.test")
    head = reopened.inspect().head
    stop = reopened._read_command("command.stop.boundary")
    assert head.owner is not None and head.owner.state == owner_state
    assert stop is not None and stop.outcome == stop_outcome
    receipt_ids = (
        receipt_log.read_text(encoding="ascii").splitlines() if receipt_log.exists() else []
    )
    assert len(receipt_ids) == receipt_count
    for receipt_id in receipt_ids:
        assert reopened._store.get_receipt(receipt_id) is not None


def test_confirmed_stop_keeps_lease_until_after_terminal_receipt(tmp_path: Path) -> None:
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    receipt_log = tmp_path / "stop-receipts.txt"
    ready = tmp_path / "ready"
    release = tmp_path / "release"
    process = subprocess.Popen(
        [
            sys.executable,
            str(helper),
            "stop-boundary",
            str(tmp_path),
            "runtime.test",
            "command.stop.lease.order",
            "CONFIRM_STOP",
            "after",
            str(receipt_log),
            str(ready),
            str(release),
        ],
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        controller = EmptyOwnerController(tmp_path, "runtime.test")
        inspection = controller.inspect()
        stop = controller._read_command("command.stop.lease.order")
        assert stop is not None and stop.outcome == "SUCCEEDED"
        assert inspection.head.owner is not None
        assert inspection.head.owner.state == "STOPPED"
        assert inspection.lock_status == "CONTENDED"
        receipt_ids = receipt_log.read_text(encoding="ascii").splitlines()
        assert len(receipt_ids) == 2
        assert all(
            controller._store.get_receipt(receipt_id) is not None for receipt_id in receipt_ids
        )
    finally:
        release.touch()
        try:
            assert process.wait(timeout=5) == 0
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    assert EmptyOwnerController(tmp_path, "runtime.test").inspect().lock_status == "AVAILABLE"


@pytest.mark.parametrize(
    ("phase", "exit_code", "owner_state", "prior_outcome", "receipt_count"),
    [
        ("before", 81, "STARTING", "PENDING", 0),
        ("after", 82, "FAILED", "UNKNOWN", 1),
    ],
)
def test_abandoned_recovery_crash_boundaries_reopen_exact_receipt(
    tmp_path: Path,
    phase: str,
    exit_code: int,
    owner_state: str,
    prior_outcome: str,
    receipt_count: int,
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    current = read_current_process_identity()
    absent = LocalProcessIdentity(
        boot_id=current.boot_id,
        pid=2_147_483_647,
        start_time_ticks=0,
    )
    assert observe_process(absent).status == "ABSENT"
    prior = _command("command.recovery.prior", "START", 0)
    controller._mutate(RegisterCommand(command=prior), time.monotonic() + 1)
    prior_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=1, owner_token="a" * 64
    )
    controller._mutate(
        ClaimStart(
            command_id=prior.command_id,
            owner_identity=prior_identity,
            process_identity=absent,
        ),
        time.monotonic() + 1,
    )
    contender = _command("command.recovery.new", "START", 1)
    controller._mutate(RegisterCommand(command=contender), time.monotonic() + 1)
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    receipt_log = tmp_path / "recovery-receipts.txt"
    completed = subprocess.run(
        [
            sys.executable,
            str(helper),
            "crash-at",
            str(tmp_path),
            "runtime.test",
            contender.command_id,
            "RECOVER_ABANDONED",
            phase,
            str(receipt_log),
        ],
        check=False,
        close_fds=True,
        capture_output=True,
        timeout=10,
    )

    assert completed.returncode == exit_code, completed.stderr
    reopened = EmptyOwnerController(tmp_path, "runtime.test")
    head = reopened.inspect().head
    prior_record = reopened._read_command(prior.command_id)
    new_record = reopened._read_command(contender.command_id)
    assert head.owner is not None and head.owner.state == owner_state
    assert prior_record is not None and prior_record.outcome == prior_outcome
    assert new_record is not None and new_record.outcome == "PENDING"
    receipt_ids = (
        receipt_log.read_text(encoding="ascii").splitlines() if receipt_log.exists() else []
    )
    assert len(receipt_ids) == receipt_count
    for receipt_id in receipt_ids:
        receipt = reopened._store.get_receipt(receipt_id)
        assert receipt is not None and receipt.operation == "RECOVER_ABANDONED"


def test_sqlite_contention_exits_through_bounded_recovery(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    start = _command("command.sqlite.busy", "START", 0)
    controller._mutate(RegisterCommand(command=start), time.monotonic() + 1)
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    receipt_log = tmp_path / "busy-receipts.txt"
    ready = tmp_path / "busy-ready"
    release = tmp_path / "busy-release"
    process = subprocess.Popen(
        [
            sys.executable,
            str(helper),
            "hold-after-claim",
            str(tmp_path),
            "runtime.test",
            start.command_id,
            str(receipt_log),
            str(ready),
            str(release),
        ],
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    database = sqlite3.connect(tmp_path / "runtime-control.sqlite", timeout=0)
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        database.execute("BEGIN IMMEDIATE")
        release.touch()
        time.sleep(2.0)
        # Roll back the empty reservation; commit may need an exclusive lock while the child reads.
        database.rollback()
        assert process.wait(timeout=5) == 2
    finally:
        release.touch()
        database.rollback()
        database.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)

    reopened = EmptyOwnerController(tmp_path, "runtime.test")
    head = reopened.inspect().head
    command = reopened._read_command(start.command_id)
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert command is not None and command.outcome == "UNKNOWN"
    receipt_ids = receipt_log.read_text(encoding="ascii").splitlines()
    receipts = [reopened._store.get_receipt(receipt_id) for receipt_id in receipt_ids]
    assert [receipt.operation for receipt in receipts if receipt is not None] == [
        "CLAIM_START",
        "REQUIRE_RECOVERY",
    ]


def test_owner_remains_running_after_parent_exits(tmp_path: Path) -> None:
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    ready = tmp_path / "parent-ready"
    release = tmp_path / "parent-release"
    parent = subprocess.Popen(
        [
            sys.executable,
            str(helper),
            "start-then-exit",
            str(tmp_path),
            "runtime.test",
            "command.parent.exit",
            str(ready),
            str(release),
        ],
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    pid_fd: int | None = None
    try:
        deadline = datetime.now(UTC) + timedelta(seconds=10)
        while not ready.exists() and datetime.now(UTC) < deadline:
            time.sleep(0.01)
        assert ready.exists()
        owner_pid = int(ready.read_text(encoding="ascii"))
        if hasattr(os, "pidfd_open"):
            pid_fd = os.pidfd_open(owner_pid)
        release.touch()
        assert parent.wait(timeout=10) == 0
        controller = EmptyOwnerController(tmp_path, "runtime.test")
        owner = controller.inspect().head.owner
        assert owner is not None
        assert owner.state == "RUNNING"
        stopped = controller.stop(_command("command.parent.exit.stop", "STOP", 1))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        release.touch()
        if pid_fd is not None:
            try:
                owner = EmptyOwnerController(tmp_path, "runtime.test").inspect().head.owner
                if owner is not None and owner.state not in ("STOPPED", "FAILED"):
                    sender = getattr(os, "pidfd_send_signal", None)
                    if callable(sender):
                        sender(pid_fd, signal.SIGTERM)
            except Exception:
                pass
            os.close(pid_fd)
        try:
            parent.wait(timeout=3)
        except subprocess.TimeoutExpired:
            parent.kill()
            parent.wait(timeout=3)


def test_owned_candidate_handles_are_retained_until_reaped(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    command = _command("command.retry", "START", 0)

    first = controller.start(command)
    assert first.command.outcome == "SUCCEEDED"
    controller._launch(command, time.monotonic() + 5)
    controller._launch(command, time.monotonic() + 5)
    assert len(controller._children) == 3
    for child in controller._children[1:]:
        child.wait(timeout=3)
    controller.inspect()
    assert len(controller._children) == 1
    controller.stop(_command("command.retry.stop", "STOP", 1))


def test_control_entry_import_does_not_load_graph_or_fake_adapter() -> None:
    script = (
        "import sys; "
        "import agent_harness.runtime.empty_owner; "
        "assert 'agent_harness.providers.fake' not in sys.modules; "
        "assert 'agent_harness.providers' not in sys.modules; "
        "assert 'agent_harness.core.graph' not in sys.modules"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", script],
        check=False,
        close_fds=True,
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr


def test_actual_owner_has_empty_environment_and_no_inherited_pipe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HARNESS_TEST_MARKER", "must-not-be-inherited")
    read_fd, write_fd = os.pipe()
    os.set_inheritable(read_fd, True)
    os.set_inheritable(write_fd, True)
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    try:
        started = controller.start(_command("command.isolation", "START", 0))
        assert started.command.acknowledged_by is not None
        owner = started.inspection.head.owner
        assert owner is not None
        pid = owner.process.pid
        process_root = Path("/proc") / str(pid)
        environment = (process_root / "environ").read_bytes()
        assert environment == b""
        assert b"HARNESS_TEST_MARKER" not in environment
        parent_pipes = {
            os.readlink(f"/proc/self/fd/{read_fd}"),
            os.readlink(f"/proc/self/fd/{write_fd}"),
        }
        child_pipes = {
            os.readlink(fd_path)
            for fd_path in (process_root / "fd").iterdir()
            if fd_path.is_symlink()
        }
        assert parent_pipes.isdisjoint(child_pipes)
        controller.stop(_command("command.isolation.stop", "STOP", 1))
    finally:
        os.close(read_fd)
        os.close(write_fd)
        _cleanup_controllers([controller])


def test_signal_requires_recovery_without_successful_stop(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    started = controller.start(_command("command.signal", "START", 0))
    assert started.command.outcome == "SUCCEEDED"
    owner_child = controller._children[0]

    owner_child.send_signal(signal.SIGTERM)
    assert owner_child.wait(timeout=3) == 2
    head = controller.inspect().head

    assert head.owner is not None
    assert head.owner.state == "RECOVERY_REQUIRED"
    assert head.stop_command is None


def test_explicit_start_recovers_only_an_absent_owner(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    started = controller.start(_command("command.crash", "START", 0))
    assert started.command.outcome == "SUCCEEDED"
    old_owner = controller._children[0]
    old_owner.kill()
    old_owner.wait(timeout=3)

    restarted = controller.start(_command("command.recover", "START", 1))

    assert restarted.command.outcome == "SUCCEEDED"
    assert restarted.command.acknowledged_by is not None
    assert restarted.command.acknowledged_by.generation == 2
    controller.stop(_command("command.recover.stop", "STOP", 2))


def test_live_owner_process_refuses_abandoned_recovery(tmp_path: Path) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    owner_identity = _journal_starting_owner(controller, read_current_process_identity())

    contender = controller.start(_command("command.live.contender", "START", 1))

    assert contender.command.outcome == "REJECTED"
    head = controller.inspect().head
    assert head.owner is not None
    assert head.owner.identity == owner_identity
    assert head.last_generation == 1


def test_unknown_owner_observation_refuses_abandoned_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller = EmptyOwnerController(tmp_path, "runtime.test")
    prior_process = read_current_process_identity()
    owner_identity = _journal_starting_owner(controller, prior_process)
    contender = _command("command.unknown.contender", "START", 1)
    controller._mutate(RegisterCommand(command=contender), time.monotonic() + 1)
    pending = controller._read_command(contender.command_id)
    assert pending is not None
    module = __import__("importlib").import_module("agent_harness.runtime.empty_owner")

    def unknown(identity: LocalProcessIdentity) -> ProcessObservation:
        return ProcessObservation(
            requested_identity=identity,
            observed_at=datetime.now(UTC),
            status="UNKNOWN",
            diagnostic="process observation is unavailable",
        )

    monkeypatch.setattr(module, "observe_process", unknown)
    with LocalOwnerLock(tmp_path) as lease:
        assert _run_owner(controller, lease, pending, lambda: False, lambda _: None) == 0

    rejected = controller._read_command(contender.command_id)
    assert rejected is not None and rejected.outcome == "REJECTED"
    head = controller.inspect().head
    assert head.owner is not None and head.owner.identity == owner_identity
    assert head.owner.state == "STARTING"


def test_zombie_owner_observation_refuses_takeover(tmp_path: Path) -> None:
    helper = Path(__file__).parents[1] / "empty_owner_process.py"
    identity_path = tmp_path / "zombie-identity.json"
    zombie = subprocess.Popen(
        [sys.executable, str(helper), "zombie-identity", str(identity_path)],
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 3
        while not identity_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert identity_path.exists()
        identity = LocalProcessIdentity.model_validate_json(
            identity_path.read_text(encoding="ascii")
        )
        zombie_deadline = time.monotonic() + 3
        observation = observe_process(identity)
        while observation.process_state != "Z" and time.monotonic() < zombie_deadline:
            time.sleep(0.01)
            observation = observe_process(identity)
        assert observation.status == "MATCH"
        assert observation.process_state == "Z"
        root = tmp_path / "harness"
        root.mkdir(mode=0o700)
        controller = EmptyOwnerController(root, "runtime.test")
        owner_identity = _journal_starting_owner(controller, identity)

        contender = controller.start(_command("command.zombie.contender", "START", 1))

        assert contender.command.outcome == "REJECTED"
        head = controller.inspect().head
        assert head.owner is not None and head.owner.identity == owner_identity
        assert head.owner.state == "STARTING"
    finally:
        zombie.wait(timeout=3)
