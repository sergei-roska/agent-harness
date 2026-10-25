"""Synchronous controller for one local EMPTY_OWNER_ONLY Runtime."""

from __future__ import annotations

import os
import secrets
import signal
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel
from agent_harness.contracts.runtime import (
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime.local import (
    LocalOwnerError,
    LocalOwnerLock,
    LocalOwnerLockContended,
    ProcessObservation,
    observe_process,
    read_current_process_identity,
)
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    ExpireCommand,
    Ready,
    RecoverAbandoned,
    RegisterCommand,
    RejectCommand,
    RequireRecovery,
    RuntimeControlCommandCursor,
    RuntimeControlHead,
    RuntimeControlOperation,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_REGISTER_SECONDS = 1.0
_COMMAND_SECONDS = 5.0
_FINAL_READ_SECONDS = 0.5
_ERROR_SECONDS = 2.0
_BUSY_TIMEOUT = 0.05
_RETRIES = 16
_PAGE_SIZE = 64


class EmptyOwnerError(Exception):
    """Base class for local empty-owner controller errors."""


class EmptyOwnerInvalidInput(EmptyOwnerError):
    """A command or explicitly provisioned root is invalid."""


class EmptyOwnerPathError(EmptyOwnerInvalidInput):
    """The explicitly provisioned state root is missing, changed or unsafe."""


class EmptyOwnerStorageError(EmptyOwnerError):
    """The durable control state could not be read or updated safely."""


class EmptyOwnerSpawnError(EmptyOwnerError):
    """A registered START could not be launched; its intent remains unresolved."""


class _CommandBudgetExpired(Exception):
    """The command wait/launch budget ended before a new action began."""


EmptyOwnerWaitStatus = Literal["RESOLVED", "TIMED_OUT"]
LockStatus = Literal["AVAILABLE", "CONTENDED", "UNKNOWN"]
StopResult = Literal["STOPPED", "EXPIRED", "RECOVERY_REQUIRED"]


class EmptyOwnerInspection(ContractModel):
    """One non-atomic observation of the journal, process and owner lock."""

    observed_at: AwareUtcTimestamp
    head: RuntimeControlHead
    process: ProcessObservation | None
    lock_status: LockStatus


class EmptyOwnerCommandResult(ContractModel):
    """Latest command observation and this call's original registration receipt."""

    command: RuntimeCommandRecord
    registration_receipt: RuntimeControlReceipt | None
    inspection: EmptyOwnerInspection
    wait_status: EmptyOwnerWaitStatus
    spawned_candidate: bool


class EmptyOwnerController:
    """Control an installed empty owner through its SQLite journal."""

    def __init__(self, state_root: Path, runtime_id: str) -> None:
        if not isinstance(state_root, Path):
            raise EmptyOwnerInvalidInput("state_root must be a pathlib.Path")
        _validate_root(state_root)
        try:
            RuntimeCommand.model_validate(
                {
                    "command_id": "validation.command",
                    "runtime_id": runtime_id,
                    "actor_ref": "validation.actor",
                    "operation": "START",
                    "target_generation": 0,
                    "requested_at": datetime.now(UTC),
                    "deadline": datetime.now(UTC) + timedelta(seconds=1),
                }
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise EmptyOwnerInvalidInput("runtime_id is invalid") from error
        self._root = state_root
        try:
            root_info = state_root.stat()
        except OSError as error:
            raise EmptyOwnerPathError("state_root is unavailable") from error
        self._root_identity = (root_info.st_dev, root_info.st_ino)
        self._runtime_id = runtime_id
        try:
            self._store = SQLiteRuntimeControlStore(
                state_root / "runtime-control.sqlite", runtime_id, timeout=_BUSY_TIMEOUT
            )
        except Exception as error:
            raise _storage_error(error) from error
        self._children: list[subprocess.Popen[bytes]] = []

    def inspect(self) -> EmptyOwnerInspection:
        return self._inspection(None)

    def _inspection(
        self, end: float | None, *, head: RuntimeControlHead | None = None
    ) -> EmptyOwnerInspection:
        self._ensure_root()
        self._prune_children()
        if head is None:
            if end is not None:
                _require_budget(end)
            try:
                head = self._store.get_head()
            except Exception as error:
                raise _storage_error(error) from error
        process: ProcessObservation | None = None
        if head.owner is not None:
            if end is not None:
                _require_budget(end)
            process = observe_process(head.owner.process)
        lock_status: LockStatus
        if end is not None:
            _require_budget(end)
        try:
            with LocalOwnerLock(self._root):
                lock_status = "AVAILABLE"
        except LocalOwnerLockContended:
            lock_status = "CONTENDED"
        except LocalOwnerError:
            lock_status = "UNKNOWN"
        return EmptyOwnerInspection(
            observed_at=datetime.now(UTC), head=head, process=process, lock_status=lock_status
        )

    def start(self, command: RuntimeCommand | object) -> EmptyOwnerCommandResult:
        valid = _validate_command(command, "START", self._runtime_id)
        return self._command(valid)

    def stop(self, command: RuntimeCommand | object) -> EmptyOwnerCommandResult:
        valid = _validate_command(command, "STOP", self._runtime_id)
        return self._command(valid)

    def _command(self, command: RuntimeCommand) -> EmptyOwnerCommandResult:
        self._ensure_root()
        self._prune_children()
        entered = time.monotonic()
        registration_end = entered + _REGISTER_SECONDS
        command_end = min(entered + _COMMAND_SECONDS, _deadline_monotonic(command, entered))
        registration = self._mutate(RegisterCommand(command=command), registration_end)
        spawned = False
        _require_budget(registration_end)
        current = self._read_command(command.command_id, registration_end)
        if current is None:
            raise EmptyOwnerStorageError("registered command is unavailable")
        if current.outcome != "PENDING":
            return self._final_result(command, registration, spawned)
        if command.operation == "START":
            if time.monotonic() >= command_end:
                return self._final_result(command, registration, spawned)
            try:
                _require_command_budget(command_end)
                head = self._store.get_head()
            except _CommandBudgetExpired:
                return self._final_result(command, registration, spawned)
            except Exception as error:
                raise _storage_error(error) from error
            bound = _command_bound(head, current)
            if not bound and time.monotonic() < command_end:
                try:
                    self._launch(command, command_end)
                    spawned = True
                except _CommandBudgetExpired:
                    return self._final_result(command, registration, spawned)
        while time.monotonic() < command_end:
            try:
                current = self._read_command(command.command_id, command_end, command_budget=True)
            except _CommandBudgetExpired:
                break
            if current is None:
                raise EmptyOwnerStorageError("registered command is unavailable")
            if current.outcome != "PENDING":
                return self._final_result(command, registration, spawned)
            time.sleep(min(0.05, max(0.0, command_end - time.monotonic())))
        return self._final_result(command, registration, spawned)

    def _launch(self, command: RuntimeCommand, command_end: float) -> None:
        _require_supported_environment()
        _require_command_budget(command_end)
        argv = [
            sys.executable,
            "-I",
            "-m",
            "agent_harness.runtime.empty_owner",
            "--state-root",
            str(self._root),
            "--runtime-id",
            self._runtime_id,
            "--command-id",
            command.command_id,
        ]
        try:
            _require_command_budget(command_end)
            child = subprocess.Popen(
                argv,
                shell=False,
                close_fds=True,
                start_new_session=True,
                cwd=self._root,
                env={},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError) as error:
            raise EmptyOwnerSpawnError(
                "START intent is registered but the owner process could not be spawned"
            ) from error
        self._children.append(child)

    def _mutate(
        self,
        operation: RuntimeControlOperation,
        end: float,
        *,
        before_apply: Callable[[RuntimeControlHead, float], None] | None = None,
    ) -> RuntimeControlReceipt:
        write_id = f"write.{uuid.uuid4().hex}"
        request: RuntimeControlWriteRequest | None = None
        for attempt in range(_RETRIES):
            _require_budget(end)
            try:
                receipt = self._store.get_receipt(write_id)
                if receipt is not None:
                    return receipt
                _require_budget(end)
                head = self._store.get_head()
                if before_apply is not None:
                    before_apply(head, end)
                if request is None:
                    request = RuntimeControlWriteRequest(
                        write_id=write_id,
                        runtime_id=self._runtime_id,
                        expected_revision=head.revision,
                        operation=operation,
                    )
                _require_budget(end)
                return self._store.apply(request)
            except RuntimeControlStoreConflict as error:
                if str(error) != "expected Runtime control revision is stale":
                    raise _storage_error(error) from error
                _require_budget(end)
                try:
                    receipt = self._store.get_receipt(write_id)
                except Exception as read_error:
                    raise _storage_error(read_error) from read_error
                if receipt is not None:
                    return receipt
                _require_budget(end)
                try:
                    head = self._store.get_head()
                except Exception as read_error:
                    raise _storage_error(read_error) from read_error
                if request is None or head.revision == request.expected_revision:
                    raise _storage_error(error) from error
                if attempt + 1 == _RETRIES:
                    raise _storage_error(error) from error
                write_id = f"write.{uuid.uuid4().hex}"
                request = None
                _sleep_bounded(end)
            except StorageUnavailable as error:
                _require_budget(end)
                try:
                    receipt = self._store.get_receipt(write_id)
                except Exception as read_error:
                    raise _storage_error(read_error) from read_error
                if receipt is not None:
                    return receipt
                if attempt + 1 == _RETRIES:
                    raise _storage_error(error) from error
                _sleep_bounded(end)
            except Exception as error:
                raise _storage_error(error) from error
        raise EmptyOwnerStorageError("control journal retry limit exhausted")

    def _read_command(
        self,
        command_id: str,
        end: float | None = None,
        *,
        command_budget: bool = False,
    ) -> RuntimeCommandRecord | None:
        if end is not None:
            if command_budget:
                _require_command_budget(end)
            else:
                _require_budget(end)
        try:
            return self._store.get_command(command_id)
        except Exception as error:
            raise _storage_error(error) from error

    def _final_result(
        self,
        request: RuntimeCommand,
        registration: RuntimeControlReceipt,
        spawned: bool,
    ) -> EmptyOwnerCommandResult:
        end = time.monotonic() + _FINAL_READ_SECONDS
        current = self._read_command(request.command_id, end)
        if current is None:
            raise EmptyOwnerStorageError("registered command is unavailable")
        _require_budget(end)
        try:
            head = self._store.get_head()
        except Exception as error:
            raise _storage_error(error) from error
        inspection = self._inspection(end, head=head)
        status: EmptyOwnerWaitStatus = "RESOLVED" if current.outcome != "PENDING" else "TIMED_OUT"
        return EmptyOwnerCommandResult(
            command=current,
            registration_receipt=registration,
            inspection=inspection,
            wait_status=status,
            spawned_candidate=spawned,
        )

    def _prune_children(self) -> None:
        retained: list[subprocess.Popen[bytes]] = []
        for child in self._children:
            if child.poll() is not None:
                try:
                    child.wait(timeout=0)
                except subprocess.TimeoutExpired:
                    retained.append(child)
            else:
                retained.append(child)
        self._children = retained

    def _ensure_root(self) -> None:
        _validate_root(self._root)
        try:
            info = self._root.stat()
        except OSError as error:
            raise EmptyOwnerPathError("state_root is unavailable") from error
        if (info.st_dev, info.st_ino) != self._root_identity:
            raise EmptyOwnerPathError("state_root identity changed after controller creation")


def _validate_command(value: object, operation: str, runtime_id: str) -> RuntimeCommand:
    try:
        data = value.model_dump() if isinstance(value, RuntimeCommand) else value
        command = RuntimeCommand.model_validate(data)
    except (ValidationError, ValueError, TypeError, AttributeError) as error:
        raise EmptyOwnerInvalidInput("Runtime command is invalid") from error
    if command.operation != operation or command.runtime_id != runtime_id:
        raise EmptyOwnerInvalidInput("Runtime command operation or identity does not match")
    return command


def _validate_root(root: Path) -> None:
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise EmptyOwnerPathError("state_root must be an existing canonical absolute path")
        info = root.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise EmptyOwnerPathError("state_root must be a non-symlink directory")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise EmptyOwnerPathError("state_root ownership or permissions are unsafe")
    except OSError as error:
        raise EmptyOwnerPathError("state_root is unavailable") from error


def _deadline_monotonic(command: RuntimeCommand, entered: float) -> float:
    remaining = (command.deadline - datetime.now(UTC)).total_seconds()
    return entered + max(0.0, remaining)


def _require_budget(end: float) -> None:
    if time.monotonic() >= end:
        raise EmptyOwnerStorageError("Runtime operation budget expired")


def _require_command_budget(end: float) -> None:
    if time.monotonic() >= end:
        raise _CommandBudgetExpired


def _sleep_bounded(end: float) -> None:
    remaining = end - time.monotonic()
    if remaining > 0:
        time.sleep(min(_BUSY_TIMEOUT, remaining))


def _require_supported_environment() -> None:
    if sys.version_info[:2] != (3, 13):
        raise EmptyOwnerSpawnError("owner process requires the supported Python 3.13 runtime")
    try:
        distribution("agent-harness")
    except PackageNotFoundError as error:
        raise EmptyOwnerSpawnError(
            "owner process requires an installed agent-harness package"
        ) from error


def _command_bound(head: RuntimeControlHead, command: RuntimeCommandRecord) -> bool:
    if command.command.operation == "START":
        return (
            head.start_command is not None
            and head.start_command.command.command_id == command.command.command_id
        )
    return (
        head.stop_command is not None
        and head.stop_command.command.command_id == command.command.command_id
    )


def _storage_error(error: Exception) -> EmptyOwnerStorageError:
    return EmptyOwnerStorageError("Runtime control storage operation failed")


def _owner_transition_guard(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    operation: RuntimeControlOperation,
    signal_pending: Callable[[], bool],
) -> Callable[[RuntimeControlHead, float], None]:
    def check(head: RuntimeControlHead, end: float) -> None:
        _require_budget(end)
        lease.validate()
        recovery_write = isinstance(operation, (RequireRecovery, RecoverAbandoned))
        if signal_pending() and not recovery_write:
            raise EmptyOwnerStorageError("signal is pending before owner transition")
        owner_identity = getattr(operation, "owner_identity", None)
        if owner_identity is not None and not isinstance(operation, ClaimStart):
            if head.owner is None or head.owner.identity != owner_identity:
                raise EmptyOwnerStorageError("owner identity changed before transition")
            if head.recovery_only and not isinstance(operation, RecoverAbandoned):
                raise EmptyOwnerStorageError("owner generation is fenced for recovery")
        if isinstance(operation, ClaimStart):
            if (
                operation.owner_identity.generation != head.last_generation + 1
                or head.owner is not None
                and head.owner.state not in ("STOPPED", "FAILED")
                or read_current_process_identity() != operation.process_identity
            ):
                raise EmptyOwnerStorageError("START claim no longer matches the Runtime head")
        command_id = getattr(operation, "command_id", None)
        if command_id is not None:
            _require_budget(end)
            command = controller._store.get_command(command_id)
            if command is None or command.outcome not in ("PENDING", "UNKNOWN"):
                raise EmptyOwnerStorageError("command changed before owner transition")
            bound = _command_bound(head, command)
            if isinstance(operation, RejectCommand) and bound:
                raise EmptyOwnerStorageError("bound command cannot be rejected by discovery")
            if (
                isinstance(operation, ExpireCommand)
                and bound
                and (
                    operation.owner_identity is None
                    or head.owner is None
                    or head.owner.identity != operation.owner_identity
                    or command.command.operation != "START"
                )
            ):
                raise EmptyOwnerStorageError("bound expiry requires the exact START owner")
            if (
                isinstance(operation, (RejectCommand, ExpireCommand))
                and command.outcome != "PENDING"
            ):
                raise EmptyOwnerStorageError("resolved command cannot be changed by discovery")
            if isinstance(operation, Ready) and (
                command.outcome != "PENDING"
                or head.start_command is None
                or head.start_command.command.command_id != command_id
                or head.owner is None
                or head.owner.state != "STARTING"
                or datetime.now(UTC) >= command.command.deadline
            ):
                raise EmptyOwnerStorageError("START is no longer eligible for readiness")
            if isinstance(operation, BeginStop) and (
                command.outcome != "PENDING"
                or command.command.operation != "STOP"
                or head.owner is None
                or head.owner.state not in ("STARTING", "RUNNING")
                or datetime.now(UTC) >= command.command.deadline
            ):
                raise EmptyOwnerStorageError("STOP is no longer eligible to begin")
            if isinstance(operation, ConfirmStop) and (
                command.command.operation != "STOP"
                or head.stop_command is None
                or head.stop_command.command.command_id != command_id
            ):
                raise EmptyOwnerStorageError("STOP confirmation lost its binding")
        if isinstance(operation, ClaimStart):
            _require_budget(end)
            command = controller._store.get_command(operation.command_id)
            if (
                command is None
                or command.outcome != "PENDING"
                or command.command.operation != "START"
                or command.command.target_generation != head.last_generation
                or _command_bound(head, command)
            ):
                raise EmptyOwnerStorageError("START is no longer eligible for claim")
        if isinstance(operation, RecoverAbandoned):
            if head.owner is None or head.owner.identity != operation.expected_owner_identity:
                raise EmptyOwnerStorageError("abandoned owner identity changed")
            observation = observe_process(head.owner.process)
            if observation.status not in ("ABSENT", "DIFFERENT_IDENTITY"):
                raise EmptyOwnerStorageError(
                    "abandoned owner is live or process identity is unknown"
                )
            _require_budget(end)
            observer = read_current_process_identity()
            if observer != operation.observer_process or observer == head.owner.process:
                raise EmptyOwnerStorageError("abandoned recovery observer identity changed")
        lease.validate()
        if signal_pending() and not recovery_write:
            raise EmptyOwnerStorageError("signal became pending before owner transition")

    return check


def _owner_mutate(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    operation: RuntimeControlOperation,
    end: float,
    signal_pending: Callable[[], bool],
) -> RuntimeControlReceipt:
    hook = getattr(controller, "_test_transition_hook", None)
    if hook is not None:
        hook(operation, "before", None)
    receipt = controller._mutate(
        operation,
        end,
        before_apply=_owner_transition_guard(controller, lease, operation, signal_pending),
    )
    if hook is not None:
        hook(operation, "after", receipt)
    return receipt


def _child_main(state_root: Path, runtime_id: str, command_id: str) -> int:
    signal_seen = False

    def mark_signal(signum: int, frame: object) -> None:
        nonlocal signal_seen
        signal_seen = True

    signal.signal(signal.SIGTERM, mark_signal)
    signal.signal(signal.SIGINT, mark_signal)
    controller = EmptyOwnerController(state_root, runtime_id)
    command = controller._read_command(command_id)
    if command is None or command.outcome != "PENDING" or command.command.operation != "START":
        return 0
    try:
        lease = LocalOwnerLock(state_root).acquire()
    except LocalOwnerLockContended:
        return 0
    except LocalOwnerError:
        return 2
    claimed: list[RuntimeOwnerIdentity] = []
    try:
        return _run_owner(controller, lease, command, lambda: signal_seen, claimed.append)
    except Exception:
        if claimed:
            pending = controller._read_command(command_id)
            if (
                pending is not None
                and pending.outcome == "PENDING"
                and pending.command.operation == "START"
                and datetime.now(UTC) >= pending.command.deadline
            ):
                if signal_seen:
                    _require_recovery(
                        controller,
                        lease,
                        "empty owner received a stop signal",
                        claimed[-1],
                        lambda: signal_seen,
                    )
                else:
                    _expire_bound_start(
                        controller, lease, command_id, claimed[-1], lambda: signal_seen
                    )
            else:
                _require_recovery(
                    controller,
                    lease,
                    "empty owner encountered an internal error",
                    claimed[-1],
                    lambda: signal_seen,
                )
        return 2
    finally:
        lease.close()


def _run_owner(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    start: RuntimeCommandRecord,
    signal_pending: Callable[[], bool],
    on_claimed: Callable[[RuntimeOwnerIdentity], None],
) -> int:
    command = start.command
    if signal_pending():
        return 2
    head = controller._store.get_head()
    current = controller._store.get_command(command.command_id)
    if current is None or current.outcome != "PENDING" or _command_bound(head, current):
        return 0
    if current.command.target_generation != head.last_generation:
        _reject(
            controller,
            current,
            "START targets a different generation",
            lease,
            signal_pending,
        )
        return 0
    if head.owner is not None and head.owner.state not in ("STOPPED", "FAILED"):
        observed = observe_process(head.owner.process)
        if observed.status in ("MATCH", "UNKNOWN"):
            _reject(
                controller,
                current,
                "prior owner process is still present or unknown",
                lease,
                signal_pending,
            )
            return 0
        lease.validate()
        if signal_pending():
            return 2
        head = controller._store.get_head()
        if head.owner is None or head.owner.process != observed.requested_identity:
            return 0
        if signal_pending():
            return 2
        lease.validate()
        operation = RecoverAbandoned(
            expected_owner_identity=head.owner.identity,
            observer_process=read_current_process_identity(),
            state="FAILED",
            reason="empty owner process is absent",
        )
        _owner_mutate(
            controller,
            lease,
            operation,
            time.monotonic() + _COMMAND_SECONDS,
            signal_pending,
        )
        head = controller._store.get_head()
        current = controller._store.get_command(command.command_id)
        if current is None or current.outcome != "PENDING":
            return 0
    identity = read_current_process_identity()
    if signal_pending():
        return 2
    owner_identity = RuntimeOwnerIdentity(
        runtime_id=command.runtime_id,
        generation=head.last_generation + 1,
        owner_token=secrets.token_hex(32),
    )
    claim = ClaimStart(
        command_id=command.command_id, owner_identity=owner_identity, process_identity=identity
    )
    _owner_mutate(
        controller,
        lease,
        claim,
        time.monotonic() + _COMMAND_SECONDS,
        signal_pending,
    )
    on_claimed(owner_identity)
    cursor: RuntimeControlCommandCursor | None = None
    while True:
        if signal_pending():
            _require_recovery(
                controller,
                lease,
                "empty owner received a stop signal",
                owner_identity,
                signal_pending,
            )
            return 2
        lease.validate()
        head = controller._store.get_head()
        if (
            head.owner is not None
            and head.owner.identity == owner_identity
            and head.owner.state == "STARTING"
        ):
            cursor, stopped = _discover_once(
                controller, lease, cursor, owner_identity, signal_pending
            )
            if stopped:
                return 0
            if signal_pending():
                _require_recovery(
                    controller,
                    lease,
                    "empty owner received a stop signal",
                    owner_identity,
                    signal_pending,
                )
                return 2
            lease.validate()
            if signal_pending():
                _require_recovery(
                    controller,
                    lease,
                    "empty owner received a stop signal",
                    owner_identity,
                    signal_pending,
                )
                return 2
            start_record = controller._store.get_command(command.command_id)
            if start_record is None:
                raise EmptyOwnerStorageError("bound START disappeared before readiness")
            if datetime.now(UTC) >= start_record.command.deadline:
                if signal_pending():
                    _require_recovery(
                        controller,
                        lease,
                        "empty owner received a stop signal",
                        owner_identity,
                        signal_pending,
                    )
                    return 2
                _expire_bound_start(
                    controller,
                    lease,
                    command.command_id,
                    owner_identity,
                    signal_pending,
                )
                return 2
            ready = Ready(command_id=command.command_id, owner_identity=owner_identity)
            _owner_mutate(
                controller,
                lease,
                ready,
                time.monotonic() + _COMMAND_SECONDS,
                signal_pending,
            )
            continue
        if head.owner is None or head.owner.identity != owner_identity:
            return 0
        if head.owner.state in ("STOPPED", "FAILED"):
            return 0
        page = controller._store.list_commands(after=cursor, limit=_PAGE_SIZE)
        for item in page.records:
            cursor = RuntimeControlCommandCursor(
                storage_revision=item.storage_revision, command_id=item.record.command.command_id
            )
            record = controller._store.get_command(item.record.command.command_id)
            if record is None or record.outcome != "PENDING":
                continue
            if signal_pending():
                _require_recovery(
                    controller,
                    lease,
                    "empty owner received a stop signal",
                    owner_identity,
                    signal_pending,
                )
                return 2
            if record.command.operation == "START":
                if record.command.command_id == command.command_id:
                    continue
                if record.command.target_generation == head.last_generation:
                    _reject(
                        controller,
                        record,
                        "another owner is active for this generation",
                        lease,
                        signal_pending,
                    )
                else:
                    _reject(
                        controller,
                        record,
                        "START targets a different generation",
                        lease,
                        signal_pending,
                    )
                continue
            if record.command.target_generation != owner_identity.generation:
                _reject(
                    controller,
                    record,
                    "STOP targets a different generation",
                    lease,
                    signal_pending,
                )
                continue
            stop_result = _settle_stop(controller, lease, record, owner_identity, signal_pending)
            if stop_result == "STOPPED":
                return 0
            if stop_result == "RECOVERY_REQUIRED":
                return 2
        if page.records:
            last = page.records[-1]
            cursor = RuntimeControlCommandCursor(
                storage_revision=last.storage_revision, command_id=last.record.command.command_id
            )
        time.sleep(0.05)


def _discover_once(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    cursor: RuntimeControlCommandCursor | None,
    identity: RuntimeOwnerIdentity,
    signal_pending: Callable[[], bool],
) -> tuple[RuntimeControlCommandCursor | None, bool]:
    if signal_pending():
        return cursor, False
    lease.validate()
    page = controller._store.list_commands(after=cursor, limit=_PAGE_SIZE)
    head = controller._store.get_head()
    for item in page.records:
        record = controller._store.get_command(item.record.command.command_id)
        if record is None or record.outcome != "PENDING":
            continue
        if signal_pending():
            return cursor, False
        bound_start_id = (
            head.start_command.command.command_id if head.start_command is not None else None
        )
        if record.command.operation == "START" and record.command.command_id == bound_start_id:
            continue
        if datetime.now(UTC) >= record.command.deadline:
            _expire(controller, record, lease, signal_pending)
            continue
        if record.command.operation == "START":
            if record.command.target_generation == head.last_generation:
                _reject(
                    controller,
                    record,
                    "another owner is starting this generation",
                    lease,
                    signal_pending,
                )
            else:
                _reject(
                    controller,
                    record,
                    "START targets a different generation",
                    lease,
                    signal_pending,
                )
            continue
        if record.command.target_generation != identity.generation:
            _reject(
                controller,
                record,
                "STOP targets a different generation",
                lease,
                signal_pending,
            )
        else:
            stop_result = _settle_stop(controller, lease, record, identity, signal_pending)
            if stop_result == "STOPPED":
                return RuntimeControlCommandCursor(
                    storage_revision=item.storage_revision,
                    command_id=item.record.command.command_id,
                ), True
            if stop_result == "RECOVERY_REQUIRED":
                return cursor, False
    if page.records:
        last = page.records[-1]
        return RuntimeControlCommandCursor(
            storage_revision=last.storage_revision, command_id=last.record.command.command_id
        ), False
    return cursor, False


def _settle_stop(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    record: RuntimeCommandRecord,
    identity: RuntimeOwnerIdentity,
    signal_pending: Callable[[], bool],
) -> StopResult:
    if datetime.now(UTC) >= record.command.deadline:
        _expire(controller, record, lease, signal_pending)
        return "EXPIRED"
    if signal_pending():
        _require_recovery(
            controller, lease, "empty owner received a stop signal", identity, signal_pending
        )
        return "RECOVERY_REQUIRED"
    lease.validate()
    begin = BeginStop(command_id=record.command.command_id, owner_identity=identity)
    _owner_mutate(
        controller,
        lease,
        begin,
        time.monotonic() + _COMMAND_SECONDS,
        signal_pending,
    )
    lease.validate()
    if signal_pending():
        _require_recovery(
            controller, lease, "empty owner received a stop signal", identity, signal_pending
        )
        return "RECOVERY_REQUIRED"
    confirm = ConfirmStop(command_id=record.command.command_id, owner_identity=identity)
    _owner_mutate(
        controller,
        lease,
        confirm,
        time.monotonic() + _COMMAND_SECONDS,
        signal_pending,
    )
    return "STOPPED"


def _reject(
    controller: EmptyOwnerController,
    record: RuntimeCommandRecord,
    reason: str,
    lease: LocalOwnerLock,
    signal_pending: Callable[[], bool],
) -> None:
    _owner_mutate(
        controller,
        lease,
        RejectCommand(command_id=record.command.command_id, reason=reason),
        time.monotonic() + _COMMAND_SECONDS,
        signal_pending,
    )


def _expire(
    controller: EmptyOwnerController,
    record: RuntimeCommandRecord,
    lease: LocalOwnerLock,
    signal_pending: Callable[[], bool],
) -> None:
    _owner_mutate(
        controller,
        lease,
        ExpireCommand(command_id=record.command.command_id),
        time.monotonic() + _COMMAND_SECONDS,
        signal_pending,
    )


def _expire_bound_start(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    command_id: str,
    identity: RuntimeOwnerIdentity,
    signal_pending: Callable[[], bool],
) -> None:
    try:
        lease.validate()
        record = controller._store.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "START"
            or datetime.now(UTC) < record.command.deadline
        ):
            return
        operation = ExpireCommand(command_id=command_id, owner_identity=identity)
        _owner_mutate(
            controller,
            lease,
            operation,
            time.monotonic() + _ERROR_SECONDS,
            signal_pending,
        )
    except Exception:
        if signal_pending():
            try:
                head = controller._store.get_head()
                if head.owner is not None and head.owner.identity == identity:
                    _require_recovery(
                        controller,
                        lease,
                        "empty owner received a stop signal",
                        identity,
                        signal_pending,
                    )
            except Exception:
                return
        return


def _require_recovery(
    controller: EmptyOwnerController,
    lease: LocalOwnerLock,
    reason: str,
    identity: RuntimeOwnerIdentity,
    signal_pending: Callable[[], bool],
) -> None:
    try:
        lease.validate()
        operation = RequireRecovery(owner_identity=identity, reason=reason)
        _owner_mutate(
            controller,
            lease,
            operation,
            time.monotonic() + _ERROR_SECONDS,
            signal_pending,
        )
    except Exception:
        return


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--runtime-id", required=True)
    parser.add_argument("--command-id", required=True)
    args = parser.parse_args(argv)
    try:
        return _child_main(Path(args.state_root), args.runtime_id, args.command_id)
    except Exception:
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "EmptyOwnerCommandResult",
    "EmptyOwnerController",
    "EmptyOwnerError",
    "EmptyOwnerInspection",
    "EmptyOwnerInvalidInput",
    "EmptyOwnerPathError",
    "EmptyOwnerSpawnError",
    "EmptyOwnerStorageError",
    "EmptyOwnerWaitStatus",
]
