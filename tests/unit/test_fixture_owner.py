from __future__ import annotations

import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any, Literal

import pytest
from test_dispatch_observations import make_observation, make_original

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime.fixture_owner import (
    FixtureOwnerCommandResult,
    FixtureOwnerController,
    FixtureOwnerInspection,
    FixtureOwnerInvalidInput,
    _CommandBudgetExpired,
    _internal_main,
    _OwnerCandidate,
    _resource_fingerprint,
)
from agent_harness.runtime.fixture_resources import FixtureRuntimeResourceConflict
from agent_harness.runtime.local import (
    LocalOwnerLock,
    ProcessObservation,
    read_current_process_identity,
)
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RegisterCommand,
    RuntimeControlOperation,
    RuntimeControlReceipt,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

RUNTIME_ID = "runtime.fixture"
DATABASES = (
    "configuration.sqlite",
    "runtime-control.sqlite",
    "submissions.sqlite",
    "dispatch-intents.sqlite",
    "dispatch-observations.sqlite",
    "cancellations.sqlite",
)


def _provision(root: Path, *, runtime_id: str = RUNTIME_ID) -> None:
    root.mkdir(mode=0o700)
    SQLiteRuntimeControlStore(root / "runtime-control.sqlite", runtime_id, mode="FIXTURE_DISPATCH")
    SQLiteConfigurationStore(root / "configuration.sqlite")
    SQLiteFixtureSubmissionStore(root / "submissions.sqlite", runtime_id)
    SQLiteFixtureDispatchIntentStore(root / "dispatch-intents.sqlite", runtime_id)
    SQLiteFixtureDispatchObservationStore(root / "dispatch-observations.sqlite", runtime_id)
    SQLiteFixtureCancellationStore(root / "cancellations.sqlite", runtime_id)


def _command(
    command_id: str,
    operation: Literal["START", "STOP"],
    target_generation: int,
    *,
    seconds: float = 5.0,
) -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME_ID,
        actor_ref="actor.fixture",
        operation=operation,
        target_generation=target_generation,
        requested_at=now,
        deadline=now + timedelta(seconds=seconds),
    )


def _wait_until(predicate: Callable[[], bool], *, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition was not reached before timeout")


def test_inspect_is_read_only_except_for_the_fixed_owner_lock(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)

    inspection = controller.inspect()

    assert isinstance(inspection, FixtureOwnerInspection)
    assert inspection.head.revision == 0
    assert inspection.head.owner is None
    assert inspection.process is None
    assert inspection.lock_status == "AVAILABLE"
    assert {path.name for path in root.iterdir()} == {*DATABASES, "runtime-owner.lock"}


def test_start_stop_and_clean_restart_use_installed_owner_process(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)

    start = _command("command.fixture.start1", "START", 0)
    started = controller.start(start)

    assert isinstance(started, FixtureOwnerCommandResult)
    assert started.wait_status == "RESOLVED"
    assert started.command.outcome == "SUCCEEDED"
    assert started.registration_receipt is not None
    assert started.registration_receipt.result == "APPLIED"
    assert started.spawned_candidate is True
    assert started.inspection.head.owner is not None
    assert started.inspection.head.owner.state == "RUNNING"
    assert started.inspection.process is not None
    assert started.inspection.process.status == "MATCH"
    assert started.inspection.lock_status == "CONTENDED"

    replay = controller.start(start)
    assert replay.command.outcome == "SUCCEEDED"
    assert replay.registration_receipt is not None
    assert replay.registration_receipt.result == "ALREADY_REGISTERED"
    assert replay.spawned_candidate is False

    stop = _command("command.fixture.stop1", "STOP", 1)
    stopped = controller.stop(stop)
    assert stopped.command.outcome == "SUCCEEDED"
    assert stopped.registration_receipt is not None
    assert stopped.inspection.head.owner is not None
    assert stopped.inspection.head.owner.state == "STOPPED"
    assert stopped.spawned_candidate is False

    def process_released() -> bool:
        current = controller.inspect()
        return (
            current.lock_status == "AVAILABLE"
            and current.process is not None
            and (current.process.status in ("ABSENT", "DIFFERENT_IDENTITY"))
        )

    _wait_until(process_released)
    restarted = controller.start(_command("command.fixture.start2", "START", 1))
    assert restarted.command.outcome == "SUCCEEDED"
    assert restarted.inspection.head.owner is not None
    assert restarted.inspection.head.owner.identity.generation == 2

    stopped_again = controller.stop(_command("command.fixture.stop2", "STOP", 2))
    assert stopped_again.command.outcome == "SUCCEEDED"
    assert stopped_again.inspection.head.owner is not None
    assert stopped_again.inspection.head.owner.state == "STOPPED"
    assert sorted(path.name for path in root.iterdir()) == sorted(
        (*DATABASES, "runtime-owner.lock")
    )


@pytest.mark.parametrize("same_command", [False, True])
def test_simultaneous_start_candidates_never_allocate_two_generations(
    tmp_path: Path, same_command: bool
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controllers = [
        FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True) for _ in range(2)
    ]
    first = _command("command.fixture.race", "START", 0)
    commands = [
        first,
        first if same_command else _command("command.fixture.race-other", "START", 0),
    ]
    barrier = Barrier(2)

    def start(index: int) -> FixtureOwnerCommandResult:
        barrier.wait(timeout=3)
        return controllers[index].start(commands[index])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(start, range(2)))

    head = controllers[0]._resources.control.get_head()
    assert head.owner is not None
    assert head.owner.identity.generation == 1
    assert head.owner.state == "RUNNING"
    records = [
        controllers[0]._resources.control.get_command(command.command_id)
        for command in {item.command_id: item for item in commands}.values()
    ]
    assert sum(record is not None and record.outcome == "SUCCEEDED" for record in records) == 1
    assert all(
        result.inspection.head.owner is None
        or result.inspection.head.owner.identity.generation == 1
        for result in results
    )

    stopped = controllers[0].stop(_command("command.fixture.race-stop", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"


@pytest.mark.parametrize(
    ("root", "runtime_id", "fixture_test_only"),
    [
        (Path("/not/read"), RUNTIME_ID, False),
        (Path("/not/read"), RUNTIME_ID, 1),
        ("/not/read", RUNTIME_ID, True),
        (Path("/not/read"), "Runtime.fixture", True),
    ],
)
def test_constructor_strict_gates_before_resource_io(
    root: object, runtime_id: object, fixture_test_only: object
) -> None:
    with pytest.raises(FixtureOwnerInvalidInput):
        FixtureOwnerController(
            root,  # type: ignore[arg-type]
            runtime_id,  # type: ignore[arg-type]
            fixture_test_only=fixture_test_only,  # type: ignore[arg-type]
        )


def _register_command(controller: FixtureOwnerController, command: RuntimeCommand) -> None:
    store = controller._resources.control
    store.apply(
        RuntimeControlWriteRequest(
            write_id=f"write.{command.command_id}",
            runtime_id=command.runtime_id,
            expected_revision=store.get_head().revision,
            operation=RegisterCommand(command=command),
        )
    )


def _apply_control_operation(
    controller: FixtureOwnerController, operation: RuntimeControlOperation, write_id: str
) -> None:
    store = controller._resources.control
    store.apply(
        RuntimeControlWriteRequest(
            write_id=write_id,
            runtime_id=RUNTIME_ID,
            expected_revision=store.get_head().revision,
            operation=operation,
        )
    )


def test_expired_historical_start_is_registered_and_freshly_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    now = datetime.now(UTC)
    command = _command("command.fixture.expired", "START", 0).model_copy(
        update={"requested_at": now - timedelta(seconds=3), "deadline": now - timedelta(seconds=1)}
    )

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("expired START attempted to spawn")

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", forbidden)
    result = controller.start(command)

    assert result.wait_status == "RESOLVED"
    assert result.command.outcome == "REJECTED"
    assert result.registration_receipt is not None
    assert result.registration_receipt.result == "APPLIED"
    assert result.spawned_candidate is False
    assert result.inspection.head.owner is None


def test_registration_that_consumes_command_budget_still_final_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    command = _command("command.fixture.short", "START", 0, seconds=0.1)
    register = controller._mutate

    def slow_register(operation: RuntimeControlOperation, *, end: float) -> RuntimeControlReceipt:
        result = register(operation, end=end)
        time.sleep(0.15)
        return result

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("expired launch budget attempted to spawn")

    monkeypatch.setattr(controller, "_mutate", slow_register)
    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", forbidden)
    result = controller.start(command)

    assert result.wait_status == "TIMED_OUT"
    assert result.command.outcome == "PENDING"
    assert result.registration_receipt is not None
    assert result.spawned_candidate is False


def test_wait_budget_expiry_still_performs_final_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    command = _command("command.fixture.wait-budget", "STOP", 1)
    original_budget = controller._budget
    final_observations: list[object] = []
    original_final_result = controller._final_result

    def expire_wait_budget(end: float | None, *, command_budget: bool = False) -> None:
        if command_budget:
            raise _CommandBudgetExpired
        original_budget(end, command_budget=command_budget)

    def record_final_result(
        request: RuntimeCommand, registration: RuntimeControlReceipt, spawned: bool
    ) -> FixtureOwnerCommandResult:
        result = original_final_result(request, registration, spawned)
        final_observations.append(result)
        return result

    monkeypatch.setattr(controller, "_budget", expire_wait_budget)
    monkeypatch.setattr(controller, "_final_result", record_final_result)

    result = controller.stop(command)

    assert result.wait_status == "TIMED_OUT"
    assert result.command.outcome == "PENDING"
    assert result.registration_receipt is not None
    assert final_observations == [result]


def test_internal_candidate_rejects_mismatched_resource_fingerprint_before_lock(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    command = _command("command.fixture.fingerprint", "START", 0)
    _register_command(controller, command)
    fingerprint = _resource_fingerprint(controller._resources)
    replacement = "0" * 64 if fingerprint != "0" * 64 else "1" * 64

    status = _internal_main(
        root,
        RUNTIME_ID,
        command.command_id,
        replacement,
        lambda: False,
        None,
    )

    assert status == 2
    assert controller._resources.control.get_head().owner is None
    assert not (root / "runtime-owner.lock").exists()


def test_primary_file_replacement_between_parent_fingerprint_and_child_refuses_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    replacement_root = tmp_path / "replacement"
    _provision(root)
    _provision(replacement_root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    original = subprocess.Popen
    children: list[subprocess.Popen[bytes]] = []
    replacement_bytes = (replacement_root / "runtime-control.sqlite").read_bytes()

    def replace_control(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        retired = tmp_path / "retired-control.sqlite"
        (root / "runtime-control.sqlite").replace(retired)
        shutil.copy2(replacement_root / "runtime-control.sqlite", root / "runtime-control.sqlite")
        child = original(argv, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", replace_control)

    with pytest.raises(FixtureRuntimeResourceConflict, match="database identity changed"):
        controller.start(_command("command.fixture.file-replacement", "START", 0))

    assert len(children) == 1
    assert children[0].wait(timeout=3) == 2
    assert (root / "runtime-control.sqlite").read_bytes() == replacement_bytes
    assert not (root / "runtime-owner.lock").exists()


def test_root_replacement_between_parent_fingerprint_and_child_refuses_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    replacement_root = tmp_path / "replacement"
    _provision(root)
    _provision(replacement_root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    original = subprocess.Popen
    children: list[subprocess.Popen[bytes]] = []

    def replace_root(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        retired = tmp_path / "retired-state"
        root.replace(retired)
        shutil.copytree(replacement_root, root)
        child = original(argv, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", replace_root)

    with pytest.raises(FixtureRuntimeResourceConflict, match="state root identity changed"):
        controller.start(_command("command.fixture.root-replacement", "START", 0))

    assert len(children) == 1
    assert children[0].wait(timeout=3) == 2
    assert not (root / "runtime-owner.lock").exists()


def test_clock_rollback_refuses_owner_claim_without_changing_control_head(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    command = _command("command.fixture.clock-rollback", "START", 0, seconds=86400)
    future = command.deadline - timedelta(seconds=2)
    controller._resources.control._clock = lambda: future
    _register_command(controller, command)
    fingerprint = _resource_fingerprint(controller._resources)

    status = _internal_main(
        root,
        RUNTIME_ID,
        command.command_id,
        fingerprint,
        lambda: False,
        None,
    )

    head = controller._resources.control.get_head()
    retained = controller._resources.control.get_command(command.command_id)
    assert status == 2, (head, retained)
    assert head.owner is None
    assert retained is not None and retained.outcome == "PENDING"


@pytest.mark.parametrize("with_observation", [False, True])
def test_nonempty_dispatch_history_refuses_fixture_owner_claim(
    tmp_path: Path, with_observation: bool
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    original = make_original(runtime_id=RUNTIME_ID)
    controller._resources.intents.register(original.intent)
    if with_observation:
        controller._resources.observations.register(make_observation(original))
    command = _command(
        "command.fixture.dispatch-gate-report"
        if with_observation
        else "command.fixture.dispatch-gate-intent",
        "START",
        0,
    )

    result = controller.start(command)

    assert result.command.outcome == "REJECTED"
    assert result.inspection.head.owner is None
    assert result.spawned_candidate is True


def test_owner_discovers_stop_beyond_the_first_bounded_command_page(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    now = datetime.now(UTC)
    for index in range(63):
        expired = _command(f"command.fixture.page-expired-{index:03}", "START", 0).model_copy(
            update={
                "requested_at": now - timedelta(seconds=3),
                "deadline": now - timedelta(seconds=1),
            }
        )
        _register_command(controller, expired)
    start = _command("command.fixture.page-start", "START", 0, seconds=10)
    _register_command(controller, start)
    stop = _command("command.fixture.page-stop", "STOP", 1, seconds=10)
    _register_command(controller, stop)

    started = controller.start(start)

    assert started.command.outcome == "SUCCEEDED"
    _wait_until(
        lambda: (
            (record := controller._resources.control.get_command(stop.command_id)) is not None
            and record.outcome != "PENDING"
        ),
        seconds=5,
    )
    stopped = controller._resources.control.get_command(stop.command_id)
    head = controller._resources.control.get_head()
    assert stopped is not None and stopped.outcome == "SUCCEEDED"
    assert head.owner is not None and head.owner.state == "STOPPED"


def test_terminal_owner_with_matching_live_process_blocks_new_generation(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    old_start = _command("command.fixture.live-terminal-start", "START", 0)
    _register_command(controller, old_start)
    old_identity = RuntimeOwnerIdentity(runtime_id=RUNTIME_ID, generation=1, owner_token="a" * 64)
    _apply_control_operation(
        controller,
        ClaimStart(
            command_id=old_start.command_id,
            owner_identity=old_identity,
            process_identity=read_current_process_identity(),
        ),
        "write.fixture.live-terminal-claim",
    )
    _apply_control_operation(
        controller,
        Ready(command_id=old_start.command_id, owner_identity=old_identity),
        "write.fixture.live-terminal-ready",
    )
    old_stop = _command("command.fixture.live-terminal-stop", "STOP", 1)
    _register_command(controller, old_stop)
    _apply_control_operation(
        controller,
        BeginStop(command_id=old_stop.command_id, owner_identity=old_identity),
        "write.fixture.live-terminal-begin-stop",
    )
    _apply_control_operation(
        controller,
        ConfirmStop(command_id=old_stop.command_id, owner_identity=old_identity),
        "write.fixture.live-terminal-confirm-stop",
    )
    old_head = controller._resources.control.get_head()
    assert old_head.owner is not None and old_head.owner.state == "STOPPED"

    result = controller.start(_command("command.fixture.live-terminal-next", "START", 1))

    assert result.command.outcome == "REJECTED"
    assert result.command.reason == "prior owner process is present or unknown"
    assert result.inspection.head.owner == old_head.owner
    assert result.inspection.head.last_generation == 1


def test_terminal_owner_with_unknown_process_observation_blocks_new_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    old_start = _command("command.fixture.unknown-terminal-start", "START", 0)
    _register_command(controller, old_start)
    old_identity = RuntimeOwnerIdentity(runtime_id=RUNTIME_ID, generation=1, owner_token="c" * 64)
    _apply_control_operation(
        controller,
        ClaimStart(
            command_id=old_start.command_id,
            owner_identity=old_identity,
            process_identity=read_current_process_identity(),
        ),
        "write.fixture.unknown-terminal-claim",
    )
    _apply_control_operation(
        controller,
        Ready(command_id=old_start.command_id, owner_identity=old_identity),
        "write.fixture.unknown-terminal-ready",
    )
    old_stop = _command("command.fixture.unknown-terminal-stop", "STOP", 1)
    _register_command(controller, old_stop)
    _apply_control_operation(
        controller,
        BeginStop(command_id=old_stop.command_id, owner_identity=old_identity),
        "write.fixture.unknown-terminal-begin-stop",
    )
    _apply_control_operation(
        controller,
        ConfirmStop(command_id=old_stop.command_id, owner_identity=old_identity),
        "write.fixture.unknown-terminal-confirm-stop",
    )
    contender = _command("command.fixture.unknown-terminal-next", "START", 1)
    _register_command(controller, contender)

    def unknown(identity: LocalProcessIdentity) -> ProcessObservation:
        return ProcessObservation(
            requested_identity=identity,
            observed_at=datetime.now(UTC),
            status="UNKNOWN",
            diagnostic="process observation is unavailable",
        )

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.observe_process", unknown)
    status = _internal_main(
        root,
        RUNTIME_ID,
        contender.command_id,
        _resource_fingerprint(controller._resources),
        lambda: False,
        None,
    )
    retained = controller._resources.control.get_command(contender.command_id)
    head = controller._resources.control.get_head()

    assert status == 0
    assert retained is not None and retained.outcome == "REJECTED"
    assert retained.reason == "prior owner process is present or unknown"
    assert head.owner is not None and head.owner.identity == old_identity
    assert head.owner.state == "STOPPED"


def test_nonterminal_prior_owner_with_live_process_is_not_taken_over(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    old_start = _command("command.fixture.nonterminal-start", "START", 0)
    _register_command(controller, old_start)
    old_identity = RuntimeOwnerIdentity(runtime_id=RUNTIME_ID, generation=1, owner_token="b" * 64)
    _apply_control_operation(
        controller,
        ClaimStart(
            command_id=old_start.command_id,
            owner_identity=old_identity,
            process_identity=read_current_process_identity(),
        ),
        "write.fixture.nonterminal-claim",
    )

    result = controller.start(_command("command.fixture.nonterminal-next", "START", 1))

    old_record = controller._resources.control.get_command(old_start.command_id)
    assert result.command.outcome == "REJECTED"
    assert result.spawned_candidate is True
    assert old_record is not None and old_record.outcome == "PENDING"
    assert result.command.reason == "prior owner process is present or unknown"
    assert result.inspection.head.owner is not None
    assert result.inspection.head.owner.identity == old_identity
    assert result.inspection.head.owner.state == "STARTING"


def test_owner_process_outlives_parent_controller_process(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    source = (
        "from datetime import UTC, datetime, timedelta\n"
        "import os\n"
        "from pathlib import Path\n"
        "from agent_harness.contracts.runtime import RuntimeCommand\n"
        "from agent_harness.runtime.fixture_owner import FixtureOwnerController\n"
        f"controller = FixtureOwnerController("
        f"Path({str(root)!r}), {RUNTIME_ID!r}, fixture_test_only=True)\n"
        "now = datetime.now(UTC)\n"
        "command = RuntimeCommand(command_id='command.fixture.parent-exit', "
        f"runtime_id={RUNTIME_ID!r}, actor_ref='actor.fixture', operation='START', "
        "target_generation=0, requested_at=now, deadline=now + timedelta(seconds=8))\n"
        "controller.start(command)\n"
        "os._exit(0)\n"
    )

    completed = subprocess.run(
        [sys.executable, "-I", "-c", source],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr
    _wait_until(
        lambda: (
            (inspection := controller.inspect()).head.owner is not None
            and inspection.head.owner.state == "RUNNING"
            and inspection.process is not None
            and inspection.process.status == "MATCH"
            and inspection.lock_status == "CONTENDED"
        )
    )
    stopped = controller.stop(_command("command.fixture.parent-exit-stop", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"


def test_owner_launch_uses_fixed_isolated_process_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    real_popen = subprocess.Popen
    launches: list[tuple[list[str], dict[str, Any]]] = []

    def capture(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        launches.append((argv, kwargs))
        return real_popen(argv, **kwargs)

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", capture)
    started = controller.start(_command("command.fixture.launch-config", "START", 0))

    assert started.command.outcome == "SUCCEEDED"
    assert len(launches) == 1
    argv, options = launches[0]
    assert argv[:3] == [sys.executable, "-I", "-m"]
    assert argv[3] == "agent_harness.runtime.fixture_owner"
    assert argv[4:] == [
        "--state-root",
        str(root),
        "--runtime-id",
        RUNTIME_ID,
        "--command-id",
        "command.fixture.launch-config",
        "--resource-identity-sha256",
        argv[-1],
    ]
    assert len(argv[-1]) == 64
    assert options["shell"] is False
    assert options["close_fds"] is True
    assert options["start_new_session"] is True
    assert options["cwd"] == root
    assert options["env"] == {}
    assert options["stdin"] is subprocess.DEVNULL
    assert options["stdout"] is subprocess.DEVNULL
    assert options["stderr"] is subprocess.DEVNULL
    stopped = controller.stop(_command("command.fixture.launch-config-stop", "STOP", 1))
    assert stopped.command.outcome == "SUCCEEDED"


def test_real_sigterm_requires_recovery_and_releases_owner_lease(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    start = controller.start(_command("command.fixture.signal", "START", 0))
    assert start.inspection.head.owner is not None
    assert start.inspection.process is not None
    assert start.inspection.process.status == "MATCH"
    pid = start.inspection.head.owner.process.pid

    os.kill(pid, signal.SIGTERM)

    _wait_until(
        lambda: (
            (inspection := controller.inspect()).head.owner is not None
            and inspection.head.owner.state == "RECOVERY_REQUIRED"
            and inspection.lock_status == "AVAILABLE"
        )
    )
    command = controller._resources.control.get_command(start.command.command.command_id)
    assert command is not None and command.outcome == "SUCCEEDED"


def test_post_claim_uncertainty_attempts_recovery_while_lease_is_held(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    command = _command("command.fixture.post-claim-error", "START", 0)
    _register_command(controller, command)

    def fail_after_claim(operation: object, phase: str, receipt: object) -> None:
        if getattr(operation, "operation", None) == "CLAIM_START" and phase == "after":
            raise RuntimeError("injected post-claim uncertainty")

    status = _internal_main(
        root,
        RUNTIME_ID,
        command.command_id,
        _resource_fingerprint(controller._resources),
        lambda: False,
        fail_after_claim,
    )

    head = controller._resources.control.get_head()
    retained = controller._resources.control.get_command(command.command_id)
    assert status == 2
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert retained is not None and retained.outcome == "UNKNOWN"


def test_held_control_database_lock_fails_bounded_without_journal_change(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    database = root / "runtime-control.sqlite"
    before = database.read_bytes()
    blocker = sqlite3.connect(database, timeout=0, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    began = time.monotonic()
    try:
        with pytest.raises(StorageUnavailable):
            controller.start(_command("command.fixture.sqlite-busy", "START", 0))
    finally:
        blocker.rollback()
        blocker.close()
    elapsed = time.monotonic() - began

    assert elapsed < 2.0
    assert database.read_bytes() == before
    assert controller._resources.control.get_command("command.fixture.sqlite-busy") is None


@pytest.mark.parametrize("failure_mode", ["ambiguous_commit", "stale_revision"])
def test_owner_mutation_reconciles_ambiguous_receipt_and_stale_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_mode: str
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    target = _command(f"command.fixture.retry-{failure_mode}", "START", 0)
    competitor = _command("command.fixture.retry-competitor", "START", 0)
    store = controller._resources.control
    original_apply = store.apply
    calls = 0
    write_ids: list[str] = []

    def interposed(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        nonlocal calls
        calls += 1
        write_ids.append(request.write_id)
        if calls == 1 and failure_mode == "ambiguous_commit":
            original_apply(request)
            raise StorageUnavailable("injected lost commit response")
        if calls == 1 and failure_mode == "stale_revision":
            original_apply(
                RuntimeControlWriteRequest(
                    write_id="write.fixture.retry-competitor",
                    runtime_id=RUNTIME_ID,
                    expected_revision=store.get_head().revision,
                    operation=RegisterCommand(command=competitor),
                )
            )
            return original_apply(request)
        return original_apply(request)

    monkeypatch.setattr(store, "apply", interposed)

    receipt = controller._mutate(RegisterCommand(command=target), end=time.monotonic() + 2.0)

    assert receipt.result == "APPLIED"
    assert calls == (1 if failure_mode == "ambiguous_commit" else 2)
    assert len(set(write_ids)) == (1 if failure_mode == "ambiguous_commit" else 2)
    target_record = store.get_command(target.command_id)
    assert target_record is not None and target_record.command == target
    if failure_mode == "stale_revision":
        assert store.get_command(competitor.command_id) is not None


@pytest.mark.parametrize(
    ("crash_operation", "crash_phase", "owner_state", "stop_outcome"),
    [
        ("CLAIM_START", "before", None, None),
        ("CLAIM_START", "after", "STARTING", None),
        ("READY", "before", "STARTING", None),
        ("READY", "after", "RUNNING", None),
        ("BEGIN_STOP", "before", "STARTING", "PENDING"),
        ("BEGIN_STOP", "after", "STOPPING", "PENDING"),
        ("CONFIRM_STOP", "before", "STOPPING", "PENDING"),
        ("CONFIRM_STOP", "after", "STOPPED", "SUCCEEDED"),
    ],
)
def test_process_crash_before_or_after_transition_preserves_exact_state(
    tmp_path: Path,
    crash_operation: str,
    crash_phase: str,
    owner_state: str | None,
    stop_outcome: str | None,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    start = _command(f"command.fixture.crash-{crash_operation.lower()}", "START", 0, seconds=10)
    _register_command(controller, start)
    stop: RuntimeCommand | None = None
    if crash_operation in ("BEGIN_STOP", "CONFIRM_STOP"):
        stop = _command(
            f"command.fixture.crash-{crash_operation.lower()}-stop", "STOP", 1, seconds=10
        )
        _register_command(controller, stop)
    fingerprint = _resource_fingerprint(controller._resources)
    source = (
        "import os\n"
        "from pathlib import Path\n"
        "from agent_harness.runtime.fixture_owner import _internal_main\n"
        f"target = {crash_operation!r}\n"
        f"crash_phase = {crash_phase!r}\n"
        "def hook(operation, phase, receipt):\n"
        "    if getattr(operation, 'operation', None) == target and phase == crash_phase:\n"
        "        os._exit(77)\n"
        f"raise SystemExit(_internal_main(Path({str(root)!r}), {RUNTIME_ID!r}, "
        f"{start.command_id!r}, {fingerprint!r}, lambda: False, hook))\n"
    )

    completed = subprocess.run(
        [sys.executable, "-I", "-c", source],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        timeout=8,
    )

    assert completed.returncode == 77, completed.stderr
    inspection = controller.inspect()
    if owner_state is None:
        assert inspection.head.owner is None
    else:
        assert inspection.head.owner is not None
        assert inspection.head.owner.state == owner_state
    assert inspection.lock_status == "AVAILABLE"
    if stop is not None and stop_outcome is not None:
        retained_stop = controller._resources.control.get_command(stop.command_id)
        assert retained_stop is not None and retained_stop.outcome == stop_outcome


def test_ready_deadline_race_uses_bound_expiry_transition(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    start = _command("command.fixture.ready-expiry", "START", 0, seconds=0.3)
    _register_command(controller, start)
    expiry_operations: list[tuple[object, str]] = []

    def delay_ready(operation: object, phase: str, receipt: object) -> None:
        if getattr(operation, "operation", None) == "READY" and phase == "before":
            time.sleep(0.5)
        if getattr(operation, "operation", None) == "EXPIRE_COMMAND":
            expiry_operations.append((operation, phase))

    status = _internal_main(
        root,
        RUNTIME_ID,
        start.command_id,
        _resource_fingerprint(controller._resources),
        lambda: False,
        delay_ready,
    )
    head = controller._resources.control.get_head()
    current = controller._resources.control.get_command(start.command_id)

    assert status == 2
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert current is not None and current.outcome == "UNKNOWN"
    assert current.runtime_state == "RECOVERY_REQUIRED"
    assert len(expiry_operations) == 2
    expiry_command = expiry_operations[0][0]
    assert getattr(expiry_command, "command_id", None) == start.command_id
    assert [phase for _, phase in expiry_operations] == ["before", "after"]


def test_retained_begin_stop_proof_allows_confirmation_after_command_deadline(
    tmp_path: Path,
) -> None:
    root = tmp_path / "state"
    _provision(root)
    resources = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)._resources
    store = resources.control
    start = _command("command.fixture.late-stop-start", "START", 0, seconds=10)
    process_identity = read_current_process_identity()
    owner_identity = RuntimeOwnerIdentity(
        runtime_id=RUNTIME_ID,
        generation=1,
        owner_token="a" * 64,
    )

    def apply(write_id: str, operation: RuntimeControlOperation) -> None:
        store.apply(
            RuntimeControlWriteRequest(
                write_id=write_id,
                runtime_id=RUNTIME_ID,
                expected_revision=store.get_head().revision,
                operation=operation,
            )
        )

    apply("write.fixture.late-stop-register-start", RegisterCommand(command=start))
    apply(
        "write.fixture.late-stop-claim",
        ClaimStart(
            command_id=start.command_id,
            owner_identity=owner_identity,
            process_identity=process_identity,
        ),
    )
    apply(
        "write.fixture.late-stop-ready",
        Ready(command_id=start.command_id, owner_identity=owner_identity),
    )
    stop = _command("command.fixture.late-stop", "STOP", 1, seconds=0.3)
    apply("write.fixture.late-stop-register-stop", RegisterCommand(command=stop))
    apply(
        "write.fixture.late-stop-begin",
        BeginStop(command_id=stop.command_id, owner_identity=owner_identity),
    )
    time.sleep(0.35)

    candidate = _OwnerCandidate(resources, lambda: False, None)
    candidate.identity = owner_identity
    candidate.process_identity = process_identity
    candidate.lease = LocalOwnerLock(root).acquire()
    try:
        assert candidate._settle_stop(stop.command_id) == "STOPPED"
    finally:
        candidate.lease.close()

    head = store.get_head()
    retained = store.get_command(stop.command_id)
    assert head.owner is not None and head.owner.state == "STOPPED"
    assert retained is not None and retained.outcome == "SUCCEEDED"


def test_expired_stop_apply_boundary_preserves_running_owner(tmp_path: Path) -> None:
    root = tmp_path / "state"
    _provision(root)
    controller = FixtureOwnerController(root, RUNTIME_ID, fixture_test_only=True)
    start = _command("command.fixture.stop-race-start", "START", 0, seconds=8)
    _register_command(controller, start)
    resources = controller._resources
    expired_stop_id = "command.fixture.stop-race-expired"
    next_stop_id = "command.fixture.stop-race-valid"

    def register(command: RuntimeCommand) -> None:
        store = resources.control
        store.apply(
            RuntimeControlWriteRequest(
                write_id=f"write.{command.command_id}",
                runtime_id=RUNTIME_ID,
                expected_revision=store.get_head().revision,
                operation=RegisterCommand(command=command),
            )
        )

    def transition_hook(operation: object, phase: str, receipt: object) -> None:
        operation_name = getattr(operation, "operation", None)
        command_id = getattr(operation, "command_id", None)
        if operation_name == "CLAIM_START" and phase == "after":
            register(_command(expired_stop_id, "STOP", 1, seconds=0.3))
        elif operation_name == "BEGIN_STOP" and phase == "before":
            time.sleep(0.5)
        elif (
            operation_name == "EXPIRE_COMMAND"
            and command_id == expired_stop_id
            and phase == "after"
        ):
            register(_command(next_stop_id, "STOP", 1, seconds=5))

    status = _internal_main(
        root,
        RUNTIME_ID,
        start.command_id,
        _resource_fingerprint(resources),
        lambda: False,
        transition_hook,
    )
    head = resources.control.get_head()
    expired_stop = resources.control.get_command(expired_stop_id)
    next_stop = resources.control.get_command(next_stop_id)

    assert status == 0
    assert head.owner is not None and head.owner.state == "STOPPED"
    assert expired_stop is not None and expired_stop.outcome == "REJECTED"
    assert next_stop is not None and next_stop.outcome == "SUCCEEDED"
