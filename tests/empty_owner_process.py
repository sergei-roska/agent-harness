"""Disposable process helpers for empty-owner process-boundary tests."""

from __future__ import annotations

import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_harness.contracts.runtime import RuntimeCommand, RuntimeOwnerIdentity
from agent_harness.runtime import EmptyOwnerController, read_current_process_identity
from agent_harness.runtime.empty_owner import (
    _owner_mutate,
    _require_recovery,
    _run_owner,
    _settle_stop,
)
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.runtime_control import (
    ClaimStart,
    Ready,
    RegisterCommand,
    RuntimeControlReceipt,
)


def _start_then_exit(
    root: Path, runtime_id: str, command_id: str, ready: Path, release: Path
) -> int:
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id=command_id,
        runtime_id=runtime_id,
        actor_ref="actor.test",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(seconds=30),
    )
    controller = EmptyOwnerController(root, runtime_id)
    controller.start(command)
    owner = controller.inspect().head.owner
    if owner is None:
        return 70
    temporary = ready.with_name(f".{ready.name}.{os.getpid()}.tmp")
    temporary.write_text(str(owner.process.pid), encoding="ascii")
    temporary.replace(ready)
    deadline = time.monotonic() + 10
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    os._exit(0)


def main(argv: list[str]) -> int:
    mode = argv[0]
    if mode == "zombie-identity":
        identity = read_current_process_identity()
        identity_file = Path(argv[1])
        temporary = identity_file.with_name(f".{identity_file.name}.{os.getpid()}.tmp")
        temporary.write_text(identity.model_dump_json(), encoding="ascii")
        temporary.replace(identity_file)
        os._exit(0)
    if mode == "start-then-exit":
        _, root, runtime_id, command_id, ready, release = argv
        return _start_then_exit(Path(root), runtime_id, command_id, Path(ready), Path(release))
    if mode == "crash-at":
        _, root, runtime_id, command_id, operation, phase, receipt_log = argv
        controller = EmptyOwnerController(Path(root), runtime_id)
        command = controller._read_command(command_id)
        if command is None:
            return 65
        lease = LocalOwnerLock(Path(root)).acquire()
        log = Path(receipt_log)

        def crash_hook(
            current_operation: object,
            current_phase: str,
            receipt: RuntimeControlReceipt | None,
        ) -> None:
            if current_phase == "after" and receipt is not None:
                with log.open("a", encoding="ascii") as stream:
                    stream.write(receipt.write_id + "\n")
            if (
                getattr(current_operation, "operation", None) == operation
                and current_phase == phase
            ):
                os._exit(81 if current_phase == "before" else 82)

        setattr(controller, "_test_transition_hook", crash_hook)
        try:
            return _run_owner(controller, lease, command, lambda: False, lambda _: None)
        finally:
            lease.close()
    if mode == "hold-after-claim":
        _, root, runtime_id, command_id, receipt_log, ready, release = argv
        state_root = Path(root)
        controller = EmptyOwnerController(state_root, runtime_id)
        command = controller._read_command(command_id)
        if command is None:
            return 65
        lease = LocalOwnerLock(state_root).acquire()
        log = Path(receipt_log)

        def hold_hook(
            current_operation: object,
            current_phase: str,
            receipt: RuntimeControlReceipt | None,
        ) -> None:
            if current_phase == "after" and receipt is not None:
                with log.open("a", encoding="ascii") as stream:
                    stream.write(receipt.write_id + "\n")
            if (
                getattr(current_operation, "operation", None) == "CLAIM_START"
                and current_phase == "after"
            ):
                Path(ready).touch()
                deadline = time.monotonic() + 10
                while not Path(release).exists() and time.monotonic() < deadline:
                    time.sleep(0.01)

        setattr(controller, "_test_transition_hook", hold_hook)
        claimed: list[RuntimeOwnerIdentity] = []
        try:
            try:
                return _run_owner(controller, lease, command, lambda: False, claimed.append)
            except Exception:
                if claimed:
                    _require_recovery(
                        controller,
                        lease,
                        "empty owner encountered an internal error",
                        claimed[-1],
                        lambda: False,
                    )
                return 2
        finally:
            lease.close()
    if mode == "stop-boundary":
        _, root, runtime_id, command_id, target, phase, receipt_log, ready, release = argv
        state_root = Path(root)
        controller = EmptyOwnerController(state_root, runtime_id)
        lease = LocalOwnerLock(state_root).acquire()
        now = datetime.now(UTC)
        start = RuntimeCommand(
            command_id="command.stop.fixture.start",
            runtime_id=runtime_id,
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=30),
        )
        controller._mutate(RegisterCommand(command=start), time.monotonic() + 1)
        owner_identity = RuntimeOwnerIdentity(
            runtime_id=runtime_id, generation=1, owner_token="f" * 64
        )
        _owner_mutate(
            controller,
            lease,
            ClaimStart(
                command_id=start.command_id,
                owner_identity=owner_identity,
                process_identity=read_current_process_identity(),
            ),
            time.monotonic() + 1,
            lambda: False,
        )
        _owner_mutate(
            controller,
            lease,
            Ready(command_id=start.command_id, owner_identity=owner_identity),
            time.monotonic() + 1,
            lambda: False,
        )
        stop = RuntimeCommand(
            command_id=command_id,
            runtime_id=runtime_id,
            actor_ref="actor.test",
            operation="STOP",
            target_generation=1,
            requested_at=datetime.now(UTC),
            deadline=datetime.now(UTC) + timedelta(seconds=30),
        )
        controller._mutate(RegisterCommand(command=stop), time.monotonic() + 1)
        record = controller._read_command(command_id)
        if record is None:
            return 66

        def stop_hook(
            current_operation: object,
            current_phase: str,
            receipt: RuntimeControlReceipt | None,
        ) -> None:
            if current_phase == "after" and receipt is not None:
                with Path(receipt_log).open("a", encoding="ascii") as stream:
                    stream.write(receipt.write_id + "\n")
            if getattr(current_operation, "operation", None) == target and current_phase == phase:
                if target == "CONFIRM_STOP" and phase == "after":
                    Path(ready).touch()
                    deadline = time.monotonic() + 10
                    while not Path(release).exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    return
                os._exit(81 if phase == "before" else 82)

        setattr(controller, "_test_transition_hook", stop_hook)
        try:
            _settle_stop(controller, lease, record, owner_identity, lambda: False)
            return 0
        finally:
            lease.close()
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
