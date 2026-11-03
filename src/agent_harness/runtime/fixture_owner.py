"""Control-only process ownership for explicitly opted-in fixture Runtime state."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter, ValidationError

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime.fixture_dispatch_lane import (
    FixtureDispatchLane,
    FixtureDispatchLaneSeam,
)
from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResources,
    open_fixture_runtime_resources,
)
from agent_harness.runtime.fixture_restart import (
    FixtureRestartConflict,
    assess_fixture_restart,
)
from agent_harness.runtime.local import (
    LocalOwnerError,
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalProcessObservationError,
    ProcessObservation,
    observe_process,
    read_current_process_identity,
)
from agent_harness.state.interfaces import StorageError, StorageUnavailable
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
    RuntimeControlCommandPage,
    RuntimeControlCommandRevision,
    RuntimeControlHead,
    RuntimeControlOperation,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_ID = TypeAdapter(OpaqueId)
_REGISTER_SECONDS = 1.0
_COMMAND_SECONDS = 5.0
_FINAL_READ_SECONDS = 0.5
_ERROR_SECONDS = 2.0
_STOP_SETTLE_SECONDS = 5.0
_BUSY_TIMEOUT = 0.05
_RETRIES = 16
_PAGE_SIZE = 64
_OWNER_MODULE = "agent_harness.runtime.fixture_owner"
_LOCK_UNKNOWN = "UNKNOWN"

WaitStatus = Literal["RESOLVED", "TIMED_OUT"]
LockStatus = Literal["AVAILABLE", "CONTENDED", "UNKNOWN"]


class FixtureOwnerError(Exception):
    """Base error for the control-only fixture owner process."""


class FixtureOwnerInvalidInput(FixtureOwnerError):
    """The explicit fixture inputs, command or installed runtime are invalid."""


class FixtureOwnerSpawnError(FixtureOwnerError):
    """A registered START candidate could not be launched."""


class FixtureOwnerInspection(ContractModel):
    """A non-atomic sample of the control head, process and owner lock."""

    observed_at: AwareUtcTimestamp
    head: RuntimeControlHead
    process: ProcessObservation | None
    lock_status: LockStatus


class FixtureOwnerCommandResult(ContractModel):
    """The latest command record and this call's original registration receipt."""

    command: RuntimeCommandRecord
    registration_receipt: RuntimeControlReceipt | None
    inspection: FixtureOwnerInspection
    wait_status: WaitStatus
    spawned_candidate: bool = Field(strict=True)


class _CommandBudgetExpired(Exception):
    """The command's wait/launch deadline passed before another operation."""


class _DeadlineRejected(Exception):
    """The journal rejected a transition because its exact command expired."""


class _LockedControl:
    """The owner's own control-store calls, each serialized by the shared control lock."""

    def __init__(self, store: SQLiteRuntimeControlStore, lock: threading.Lock) -> None:
        self._store = store
        self._lock = lock

    def get_head(self) -> RuntimeControlHead:
        with self._lock:
            return self._store.get_head()

    def get_command(self, command_id: str) -> RuntimeCommandRecord | None:
        with self._lock:
            return self._store.get_command(command_id)

    def get_receipt(self, write_id: str) -> RuntimeControlReceipt | None:
        with self._lock:
            return self._store.get_receipt(write_id)

    def list_commands(
        self, *, after: RuntimeControlCommandCursor | None = None, limit: int = 64
    ) -> RuntimeControlCommandPage:
        with self._lock:
            return self._store.list_commands(after=after, limit=limit)

    def apply(self, request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        with self._lock:
            return self._store.apply(request)


class _OwnerCandidate:
    def __init__(
        self,
        resources: FixtureRuntimeResources,
        signal_pending: Callable[[], bool],
        transition_hook: Callable[
            [RuntimeControlOperation, str, RuntimeControlReceipt | None], None
        ]
        | None,
        *,
        lane_test_seam: FixtureDispatchLaneSeam | None = None,
    ) -> None:
        self.resources = resources
        self.control_lock = threading.Lock()
        self.control = _LockedControl(resources.control, self.control_lock)
        self.lane: FixtureDispatchLane | None = None
        self.lane_test_seam = lane_test_seam
        self.lease: LocalOwnerLock | None = None
        self.signal_pending = signal_pending
        self.transition_hook = transition_hook
        self.identity: RuntimeOwnerIdentity | None = None
        self.process_identity: LocalProcessIdentity | None = None

    def run(self, command_id: str) -> int:
        return self._run(command_id)

    def _run(self, command_id: str) -> int:
        self._validate_resources()
        if self.signal_pending():
            return 2
        try:
            lease = LocalOwnerLock(self.resources.state_root).acquire()
        except LocalOwnerLockContended:
            return 0
        except LocalOwnerError:
            return 2
        self.lease = lease
        try:
            try:
                self.process_identity = read_current_process_identity()
                return self._run_locked(command_id)
            except Exception:
                if self.identity is not None:
                    self._require_recovery("fixture owner could not safely continue")
                return 2
        finally:
            try:
                self._drain_lane()
            finally:
                self.lease = None
                lease.close()

    def _run_locked(self, command_id: str) -> int:
        self._check_boundary(None)
        head = self.control.get_head()
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "START"
            or _command_bound(head, record)
        ):
            return 0
        if self.signal_pending():
            return 2
        if datetime.now(UTC) >= record.command.deadline:
            self._mutate(
                ExpireCommand(command_id=command_id),
                guard=lambda current: self._guard_expire(current, None, command_id),
            )
            return 0
        if record.command.target_generation != head.last_generation:
            self._reject_or_expire(command_id, "START targets a different generation")
            return 0

        previous_owner = head.owner
        process_identity = self.process_identity
        if process_identity is None:
            raise FixtureOwnerError("candidate process identity is unavailable")
        if previous_owner is None and head.recovery_only:
            self._reject_or_expire(command_id, "Runtime recovery fence has no prior owner")
            return 0
        if previous_owner is not None:
            previous_process = observe_process(previous_owner.process)
            if previous_process.status not in ("ABSENT", "DIFFERENT_IDENTITY"):
                self._reject_or_expire(command_id, "prior owner process is present or unknown")
                return 0

        try:
            self._assess_restart_history()
        except FixtureRestartConflict:
            self._reject_or_expire(command_id, "retained fixture work is inconsistent")
            return 0
        current_request = self.control.get_command(command_id)
        if current_request is None or current_request.outcome != "PENDING":
            return 0
        if datetime.now(UTC) >= current_request.command.deadline:
            self._mutate(
                ExpireCommand(command_id=command_id),
                guard=lambda current: self._guard_expire(current, None, command_id),
            )
            return 0

        if previous_owner is not None and previous_owner.state in (
            "STARTING",
            "RUNNING",
            "STOPPING",
            "RECOVERY_REQUIRED",
        ):
            reason = "absent owner process; retained fixture work passed the closure gate"
            try:
                self._mutate(
                    RecoverAbandoned(
                        expected_owner_identity=previous_owner.identity,
                        observer_process=process_identity,
                        state="FAILED",
                        reason=reason,
                    ),
                    end=_end_at(record.command.deadline),
                    guard=lambda current: self._guard_recover_abandoned(
                        current, command_id, previous_owner.identity
                    ),
                )
            except _DeadlineRejected:
                self._expire_unbound_start(command_id)
                return 0
            head = self.control.get_head()
            record = self.control.get_command(command_id)
            if record is None or record.outcome != "PENDING":
                return 0
        elif previous_owner is not None and previous_owner.state not in ("STOPPED", "FAILED"):
            return 0

        self.identity = RuntimeOwnerIdentity(
            runtime_id=record.command.runtime_id,
            generation=head.last_generation + 1,
            owner_token=secrets.token_hex(32),
        )
        claim = ClaimStart(
            command_id=command_id,
            owner_identity=self.identity,
            process_identity=process_identity,
        )
        try:
            self._mutate(
                claim,
                end=_end_at(record.command.deadline),
                guard=lambda current: self._guard_claim(
                    current,
                    command_id,
                    process_identity,
                    None if previous_owner is None else previous_owner.identity,
                ),
            )
        except _DeadlineRejected:
            self.identity = None
            self._expire_unbound_start(command_id)
            return 0
        return self._run_owned(command_id, process_identity)

    def _run_owned(self, command_id: str, process_identity: LocalProcessIdentity) -> int:
        assert self.identity is not None
        cursor: RuntimeControlCommandCursor | None = None
        while True:
            self._check_boundary(self.identity)
            if self.signal_pending():
                self._require_recovery("fixture owner received a stop signal")
                return 2
            head = self.control.get_head()
            if head.owner is None or head.owner.identity != self.identity:
                return 0
            if head.owner.state in ("STOPPED", "FAILED"):
                return 0
            if head.owner.state == "RECOVERY_REQUIRED":
                return 2

            page = self.control.list_commands(after=cursor, limit=_PAGE_SIZE)
            cursor = self._last_cursor(page.records, cursor)
            stopped = self._process_page(page.records, command_id, process_identity)
            if stopped:
                return 0
            if self.signal_pending():
                self._require_recovery("fixture owner received a stop signal")
                return 2

            head = self.control.get_head()
            if head.owner is None or head.owner.identity != self.identity:
                return 0
            if head.owner.state == "STARTING":
                self._check_boundary(self.identity)
                if self.signal_pending():
                    self._require_recovery("fixture owner received a stop signal")
                    return 2
                current = self.control.get_command(command_id)
                if (
                    current is None
                    or current.outcome != "PENDING"
                    or not _command_bound(head, current)
                ):
                    raise FixtureOwnerError("bound START changed before readiness")
                if datetime.now(UTC) >= current.command.deadline:
                    self._mutate(
                        ExpireCommand(command_id=command_id, owner_identity=self.identity),
                        guard=lambda value: self._guard_expire(value, self.identity, command_id),
                    )
                    return 2
                try:
                    self._mutate(
                        Ready(command_id=command_id, owner_identity=self.identity),
                        end=_end_at(current.command.deadline),
                        guard=lambda value: self._guard_ready(value, command_id),
                    )
                except _DeadlineRejected:
                    self._expire_bound_start(command_id)
                    return 2
                self._start_lane(command_id)
                continue
            if head.owner.state == "STOPPING":
                stop = head.stop_command
                if stop is None:
                    raise FixtureOwnerError("bound STOP disappeared")
                if self._settle_stop(stop.command.command_id) == "STOPPED":
                    return 0
            elif self.lane is not None and head.owner.state == "RUNNING":
                self.lane.step()
                if self.lane.failure is not None:
                    raise FixtureOwnerError("fixture dispatch lane failed")
            _sleep_bounded(None)

    def _process_page(
        self,
        records: tuple[RuntimeControlCommandRevision, ...],
        start_command_id: str,
        process_identity: LocalProcessIdentity,
    ) -> bool:
        assert self.identity is not None
        for item in records:
            self._check_boundary(self.identity)
            if self.signal_pending():
                return False
            record = self.control.get_command(item.record.command.command_id)
            if record is None or record.outcome != "PENDING":
                continue
            head = self.control.get_head()
            if head.owner is None or head.owner.identity != self.identity:
                return True
            if _command_bound(head, record):
                if record.command.command_id == start_command_id:
                    continue
                if record.command.operation == "STOP" and head.owner.state == "STOPPING":
                    if self._settle_stop(record.command.command_id) == "STOPPED":
                        return True
                continue
            if datetime.now(UTC) >= record.command.deadline:
                expired_id = record.command.command_id
                self._mutate(
                    ExpireCommand(command_id=expired_id),
                    guard=lambda current: self._guard_expire(current, None, expired_id),
                )
                continue
            if record.command.operation == "START":
                self._reject(record.command.command_id, "another owner holds the Runtime")
                continue
            if record.command.target_generation != self.identity.generation:
                self._reject(record.command.command_id, "STOP targets a different generation")
                continue
            if self.signal_pending():
                return False
            if self._settle_stop(record.command.command_id) == "STOPPED":
                return True
        return False

    def _settle_stop(self, command_id: str) -> Literal["STOPPED", "EXPIRED", "UNRESOLVED"]:
        assert self.identity is not None
        if self.signal_pending():
            return "UNRESOLVED"
        head = self.control.get_head()
        current = self.control.get_command(command_id)
        if current is None or current.outcome != "PENDING":
            return "UNRESOLVED"
        retained_begin = (
            head.owner is not None
            and head.owner.identity == self.identity
            and head.owner.state == "STOPPING"
            and head.stop_command is not None
            and head.stop_command.command.command_id == command_id
            and current.command.operation == "STOP"
            and _command_bound(head, current)
        )
        if not retained_begin and datetime.now(UTC) >= current.command.deadline:
            self._mutate(
                ExpireCommand(command_id=command_id),
                guard=lambda value: self._guard_expire(value, None, command_id),
            )
            return "EXPIRED"
        if not retained_begin:
            begin = BeginStop(command_id=command_id, owner_identity=self.identity)
            try:
                self._mutate(
                    begin,
                    guard=lambda value: self._guard_begin_stop(value, command_id),
                )
            except _DeadlineRejected:
                self._expire_unbound_stop(command_id)
                return "EXPIRED"
        self._drain_lane()
        settled_at = time.monotonic()
        confirm = ConfirmStop(command_id=command_id, owner_identity=self.identity)
        self._mutate(
            confirm,
            end=settled_at + _STOP_SETTLE_SECONDS,
            guard=lambda value: self._guard_confirm_stop(value, command_id),
        )
        return "STOPPED"

    def _expire_unbound_stop(self, command_id: str) -> None:
        assert self.identity is not None
        self._check_boundary(self.identity)
        head = self.control.get_head()
        current = self.control.get_command(command_id)
        if (
            head.owner is None
            or head.owner.identity != self.identity
            or head.owner.state not in ("STARTING", "RUNNING")
            or current is None
            or current.outcome != "PENDING"
            or current.command.operation != "STOP"
            or _command_bound(head, current)
            or datetime.now(UTC) < current.command.deadline
            or self.signal_pending()
        ):
            raise FixtureOwnerError("STOP expiry could not be verified after BEGIN_STOP refusal")
        self._mutate(
            ExpireCommand(command_id=command_id),
            end=time.monotonic() + _ERROR_SECONDS,
            guard=lambda value: self._guard_expire(value, None, command_id),
        )

    def _expire_bound_start(self, command_id: str) -> None:
        assert self.identity is not None
        self._check_boundary(self.identity)
        head = self.control.get_head()
        current = self.control.get_command(command_id)
        if (
            self.signal_pending()
            or head.owner is None
            or head.owner.identity != self.identity
            or head.owner.state != "STARTING"
            or current is None
            or current.outcome != "PENDING"
            or current.command.operation != "START"
            or not _command_bound(head, current)
            or datetime.now(UTC) < current.command.deadline
        ):
            raise FixtureOwnerError("START expiry could not be verified after READY refusal")
        self._mutate(
            ExpireCommand(command_id=command_id, owner_identity=self.identity),
            end=time.monotonic() + _ERROR_SECONDS,
            guard=lambda value: self._guard_expire(value, self.identity, command_id),
        )

    def _expire_unbound_start(self, command_id: str) -> None:
        self._check_boundary(None)
        head = self.control.get_head()
        current = self.control.get_command(command_id)
        if (
            self.signal_pending()
            or current is None
            or current.outcome != "PENDING"
            or current.command.operation != "START"
            or _command_bound(head, current)
            or datetime.now(UTC) < current.command.deadline
        ):
            raise FixtureOwnerError("unbound START expiry could not be verified")
        self._mutate(
            ExpireCommand(command_id=command_id),
            end=time.monotonic() + _ERROR_SECONDS,
            guard=lambda value: self._guard_expire(value, None, command_id),
        )

    def _assess_restart_history(self) -> None:
        if self.lease is None:
            raise FixtureOwnerError("fixture restart assessment requires the Runtime lease")
        assess_fixture_restart(self.resources, self.lease, fixture_test_only=True)

    @staticmethod
    def _last_cursor(
        records: tuple[RuntimeControlCommandRevision, ...],
        current: RuntimeControlCommandCursor | None,
    ) -> RuntimeControlCommandCursor | None:
        if not records:
            return current
        item = records[-1]
        return RuntimeControlCommandCursor(
            storage_revision=item.storage_revision,
            command_id=item.record.command.command_id,
        )

    def _reject(self, command_id: str, reason: str) -> None:
        before_claim = self.identity is None
        operation = RejectCommand(command_id=command_id, reason=reason)
        if before_claim:
            self._mutate(
                operation,
                guard=lambda head: self._guard_reject_unowned(head, command_id, reason),
            )
        else:
            self._mutate(
                operation,
                guard=lambda head: self._guard_reject(head, command_id),
            )

    def _reject_or_expire(self, command_id: str, reason: str) -> None:
        try:
            self._reject(command_id, reason)
        except _DeadlineRejected:
            self._expire_unbound_start(command_id)

    def _guard_reject_unowned(self, head: RuntimeControlHead, command_id: str, reason: str) -> None:
        self._check_boundary(None)
        if (
            self.process_identity is None
            or read_current_process_identity() != self.process_identity
        ):
            raise FixtureOwnerError("candidate process identity changed before rejection")
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "START"
            or _command_bound(head, record)
        ):
            raise FixtureOwnerError("only an unbound pending START can be rejected")
        if reason == "Runtime recovery fence has no prior owner":
            incompatible = (
                head.recovery_only
                and head.owner is None
                and record.command.target_generation == head.last_generation
            )
        elif reason == "prior owner process is present or unknown":
            if head.owner is None:
                raise FixtureOwnerError("prior owner disappeared")
            incompatible = (
                record.command.target_generation == head.last_generation
                and observe_process(head.owner.process).status
                not in ("ABSENT", "DIFFERENT_IDENTITY")
            )
        elif reason == "START targets a different generation":
            incompatible = record.command.target_generation != head.last_generation
        elif reason == "retained fixture work is inconsistent":
            if (
                record.command.target_generation != head.last_generation
                or head.owner is not None
                and observe_process(head.owner.process).status
                not in ("ABSENT", "DIFFERENT_IDENTITY")
            ):
                raise FixtureOwnerError("START refusal basis changed")
            try:
                self._assess_restart_history()
            except FixtureRestartConflict:
                incompatible = True
            else:
                incompatible = False
        else:
            raise FixtureOwnerError("candidate rejection reason is unsupported")
        if not incompatible:
            raise FixtureOwnerError("candidate START is no longer incompatible")
        current_head = self.control.get_head()
        current = self.control.get_command(command_id)
        if (
            self.signal_pending()
            or self.process_identity is None
            or read_current_process_identity() != self.process_identity
            or current is None
            or current.outcome != "PENDING"
            or current.command.operation != "START"
            or _command_bound(current_head, current)
        ):
            raise FixtureOwnerError("candidate rejection basis changed")
        if reason == "START targets a different generation":
            still_incompatible = current.command.target_generation != current_head.last_generation
        elif reason == "Runtime recovery fence has no prior owner":
            still_incompatible = current_head.recovery_only and current_head.owner is None
        elif reason == "prior owner process is present or unknown":
            still_incompatible = (
                current_head.owner is not None
                and current.command.target_generation == current_head.last_generation
                and observe_process(current_head.owner.process).status
                not in ("ABSENT", "DIFFERENT_IDENTITY")
            )
        else:
            if current.command.target_generation != current_head.last_generation:
                raise FixtureOwnerError("START refusal basis changed")
            if current_head.owner is not None and observe_process(
                current_head.owner.process
            ).status not in ("ABSENT", "DIFFERENT_IDENTITY"):
                raise FixtureOwnerError("START refusal basis changed")
            try:
                self._assess_restart_history()
            except FixtureRestartConflict:
                still_incompatible = True
            else:
                still_incompatible = False
        if not still_incompatible:
            raise FixtureOwnerError("candidate rejection basis changed")
        if datetime.now(UTC) >= current.command.deadline:
            raise _DeadlineRejected
        if (
            self.signal_pending()
            or self.process_identity is None
            or read_current_process_identity() != self.process_identity
        ):
            raise FixtureOwnerError("candidate identity changed during refusal assessment")

    def _guard_claim(
        self,
        head: RuntimeControlHead,
        command_id: str,
        process_identity: LocalProcessIdentity,
        previous_identity: RuntimeOwnerIdentity | None,
    ) -> None:
        self._check_boundary(None)
        if self.signal_pending() or read_current_process_identity() != process_identity:
            raise FixtureOwnerError("candidate identity changed before claim")
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "START"
            or record.command.target_generation != head.last_generation
            or _command_bound(head, record)
            or head.start_command is not None
            or head.stop_command is not None
            or (
                head.recovery_only
                and (head.owner is None or head.owner.state not in ("STOPPED", "FAILED"))
            )
            or (None if head.owner is None else head.owner.identity) != previous_identity
        ):
            raise FixtureOwnerError("START eligibility changed before claim")
        if head.owner is not None:
            previous = observe_process(head.owner.process)
            if previous.status not in ("ABSENT", "DIFFERENT_IDENTITY"):
                raise FixtureOwnerError("prior owner process is live or unknown")
        if datetime.now(UTC) >= record.command.deadline:
            raise FixtureOwnerError("START eligibility expired before claim")
        self._assess_restart_history()
        self._check_boundary(None)
        current = self.control.get_command(command_id)
        current_head = self.control.get_head()
        if (
            self.signal_pending()
            or read_current_process_identity() != process_identity
            or current is None
            or current.outcome != "PENDING"
            or _command_bound(current_head, current)
            or current.command.target_generation != current_head.last_generation
            or current_head.start_command is not None
            or current_head.stop_command is not None
            or (
                current_head.recovery_only
                and (
                    current_head.owner is None
                    or current_head.owner.state not in ("STOPPED", "FAILED")
                )
            )
            or (None if current_head.owner is None else current_head.owner.identity)
            != previous_identity
            or datetime.now(UTC) >= current.command.deadline
            or current_head.owner is not None
            and observe_process(current_head.owner.process).status
            not in ("ABSENT", "DIFFERENT_IDENTITY")
        ):
            raise FixtureOwnerError("START eligibility changed during restart assessment")

    def _guard_recover_abandoned(
        self,
        head: RuntimeControlHead,
        command_id: str,
        previous_identity: RuntimeOwnerIdentity,
    ) -> None:
        self._check_boundary(None)
        if (
            self.signal_pending()
            or self.process_identity is None
            or read_current_process_identity() != self.process_identity
        ):
            raise FixtureOwnerError("candidate identity changed before abandoned recovery")
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "START"
            or _command_bound(head, record)
            or record.command.target_generation != head.last_generation
            or datetime.now(UTC) >= record.command.deadline
            or head.owner is None
            or head.owner.identity != previous_identity
            or head.owner.state not in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED")
            or observe_process(head.owner.process).status not in ("ABSENT", "DIFFERENT_IDENTITY")
        ):
            raise FixtureOwnerError("abandoned owner recovery is no longer eligible")
        self._assess_restart_history()
        self._check_boundary(None)
        current = self.control.get_command(command_id)
        current_head = self.control.get_head()
        if (
            self.signal_pending()
            or read_current_process_identity() != self.process_identity
            or current is None
            or current.outcome != "PENDING"
            or _command_bound(current_head, current)
            or current.command.target_generation != current_head.last_generation
            or datetime.now(UTC) >= current.command.deadline
            or current_head.owner is None
            or current_head.owner.identity != previous_identity
            or current_head.owner.state
            not in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED")
            or observe_process(current_head.owner.process).status
            not in ("ABSENT", "DIFFERENT_IDENTITY")
        ):
            raise FixtureOwnerError("abandoned owner changed during restart assessment")

    def _guard_ready(self, head: RuntimeControlHead, command_id: str) -> None:
        self._check_boundary(self.identity)
        if self.signal_pending() or head.owner is None or head.owner.identity != self.identity:
            raise FixtureOwnerError("owner identity changed before readiness")
        record = self.control.get_command(command_id)
        if record is not None and datetime.now(UTC) >= record.command.deadline:
            raise _DeadlineRejected
        if (
            record is None
            or record.outcome != "PENDING"
            or head.owner.state != "STARTING"
            or not _command_bound(head, record)
        ):
            raise FixtureOwnerError("START eligibility changed before readiness")
        self._assess_restart_history()
        self._check_boundary(self.identity)
        current = self.control.get_command(command_id)
        if current is not None and datetime.now(UTC) >= current.command.deadline:
            raise _DeadlineRejected
        if (
            self.signal_pending()
            or current is None
            or current.outcome != "PENDING"
            or not _command_bound(self.control.get_head(), current)
            or datetime.now(UTC) >= current.command.deadline
        ):
            raise FixtureOwnerError("START eligibility changed during readiness assessment")

    def _guard_begin_stop(self, head: RuntimeControlHead, command_id: str) -> None:
        self._check_boundary(self.identity)
        if self.signal_pending() or head.owner is None or head.owner.identity != self.identity:
            raise FixtureOwnerError("owner identity changed before STOP")
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome != "PENDING"
            or record.command.operation != "STOP"
            or record.command.target_generation != self.identity.generation
            or _command_bound(head, record)
            or head.owner.state not in ("STARTING", "RUNNING")
            or datetime.now(UTC) >= record.command.deadline
        ):
            raise FixtureOwnerError("STOP eligibility changed before BEGIN_STOP")

    def _guard_confirm_stop(self, head: RuntimeControlHead, command_id: str) -> None:
        self._check_boundary(self.identity)
        if self.signal_pending() or head.owner is None or head.owner.identity != self.identity:
            raise FixtureOwnerError("owner identity changed before confirmation")
        record = self.control.get_command(command_id)
        if (
            record is None
            or record.outcome not in ("PENDING", "UNKNOWN")
            or record.command.operation != "STOP"
            or not _command_bound(head, record)
            or head.owner.state != "STOPPING"
        ):
            raise FixtureOwnerError("STOP binding changed before confirmation")

    def _guard_reject(self, head: RuntimeControlHead, command_id: str) -> None:
        self._check_boundary(self.identity)
        if head.owner is None or head.owner.identity != self.identity:
            raise FixtureOwnerError("owner identity changed before command rejection")
        current = self.control.get_command(command_id)
        if current is None or current.outcome != "PENDING" or _command_bound(head, current):
            raise FixtureOwnerError("only an unbound pending command can be rejected")
        if current.command.operation == "START":
            incompatible = True
        else:
            incompatible = current.command.target_generation != self.identity.generation
        if not incompatible:
            raise FixtureOwnerError("command is no longer incompatible")

    def _guard_expire(
        self,
        head: RuntimeControlHead,
        owner_identity: RuntimeOwnerIdentity | None = None,
        command_id: str | None = None,
    ) -> None:
        self._check_boundary(self.identity if self.lease is not None else None)
        identifier = command_id
        if identifier is None:
            raise FixtureOwnerError("expiry command is unavailable")
        current = self.control.get_command(identifier)
        if (
            current is None
            or current.outcome != "PENDING"
            or datetime.now(UTC) < current.command.deadline
        ):
            raise FixtureOwnerError("command is not expired")
        bound = _command_bound(head, current)
        if bound and (
            owner_identity is None or head.owner is None or head.owner.identity != owner_identity
        ):
            raise FixtureOwnerError("bound expiry requires the current owner")
        if not bound and owner_identity is not None:
            raise FixtureOwnerError("unbound expiry cannot claim an owner")

    def _validate_resources(self) -> None:
        # resources.validate() reads the control head, so it is a control-store call too.
        with self.control_lock:
            self.resources.validate()

    def _check_boundary(self, owner_identity: RuntimeOwnerIdentity | None) -> None:
        self._validate_resources()
        if self.lease is not None:
            self.lease.validate()
            if (
                self.process_identity is None
                or read_current_process_identity() != self.process_identity
            ):
                raise FixtureOwnerError("candidate process identity changed")
        if owner_identity is not None:
            head = self.control.get_head()
            if head.owner is None or head.owner.identity != owner_identity:
                raise FixtureOwnerError("owner identity changed")
            if head.owner.process != self.process_identity:
                raise FixtureOwnerError("owner process identity changed")

    @staticmethod
    def _budget(end: float) -> None:
        if time.monotonic() >= end:
            raise FixtureOwnerError("fixture owner operation budget expired")

    def _mutate(
        self,
        operation: RuntimeControlOperation,
        *,
        end: float | None = None,
        guard: Callable[[RuntimeControlHead], None] | None = None,
    ) -> RuntimeControlReceipt:
        if end is None:
            end = time.monotonic() + _COMMAND_SECONDS
        write_id = _new_write_id()
        request: RuntimeControlWriteRequest | None = None
        for attempt in range(_RETRIES):
            self._budget(end)
            owner_identity = (
                None
                if self.lease is None or operation.operation in ("CLAIM_START", "RECOVER_ABANDONED")
                else self.identity
            )
            self._check_boundary(owner_identity)
            receipt = self.control.get_receipt(write_id)
            if receipt is not None:
                return receipt
            head = self.control.get_head()
            if guard is not None and operation.operation not in (
                "CLAIM_START",
                "READY",
                "RECOVER_ABANDONED",
            ):
                guard(head)
            if request is None:
                request = RuntimeControlWriteRequest(
                    write_id=write_id,
                    runtime_id=self.resources.runtime_id,
                    expected_revision=head.revision,
                    operation=operation,
                )
            self._budget(end)
            owner_identity = (
                None
                if self.lease is None or operation.operation in ("CLAIM_START", "RECOVER_ABANDONED")
                else self.identity
            )
            self._check_boundary(owner_identity)
            if self.transition_hook is not None:
                self.transition_hook(operation, "before", None)
            if guard is not None and (
                operation.operation in ("CLAIM_START", "READY", "RECOVER_ABANDONED")
                or operation.operation == "REJECT_COMMAND"
                and self.identity is None
            ):
                guard(self.control.get_head())
            self._budget(end)
            try:
                receipt = self.control.apply(request)
            except RuntimeControlStoreConflict as error:
                receipt = self.control.get_receipt(write_id)
                if receipt is not None:
                    self._after_transition(operation, receipt)
                    return receipt
                actual = self.control.get_head()
                if actual.revision == request.expected_revision:
                    if str(error) == "command is outside its eligible deadline":
                        raise _DeadlineRejected from error
                    raise
                if attempt + 1 >= _RETRIES:
                    raise
                write_id = _new_write_id()
                request = None
                _sleep_bounded(end)
                continue
            except StorageUnavailable as error:
                receipt = self.control.get_receipt(write_id)
                if receipt is not None:
                    self._after_transition(operation, receipt)
                    return receipt
                actual = self.control.get_head()
                if actual.revision != request.expected_revision:
                    if attempt + 1 >= _RETRIES:
                        raise error
                    write_id = _new_write_id()
                    request = None
                elif attempt + 1 >= _RETRIES:
                    raise
                _sleep_bounded(end)
                continue
            except StorageError:
                receipt = self.control.get_receipt(write_id)
                if receipt is not None:
                    self._after_transition(operation, receipt)
                    return receipt
                raise
            self._after_transition(operation, receipt)
            return receipt
        raise FixtureOwnerError("control journal retry limit exhausted")

    def _after_transition(
        self, operation: RuntimeControlOperation, receipt: RuntimeControlReceipt
    ) -> None:
        if self.transition_hook is not None:
            self.transition_hook(operation, "after", receipt)

    def _start_lane(self, command_id: str) -> None:
        if self.identity is None or self.lease is None:
            raise FixtureOwnerError("fixture dispatch lane needs a claimed owner")
        self.lane = FixtureDispatchLane(
            self.resources,
            self.lease,
            self.identity,
            command_id,
            self.control_lock,
            seam=self.lane_test_seam,
        )

    def _drain_lane(self) -> None:
        lane = self.lane
        if lane is not None:
            lane.drain()

    def _require_recovery(self, reason: str) -> None:
        self._drain_lane()
        identity = self.identity
        if identity is None or self.lease is None:
            return
        try:
            self._mutate(
                RequireRecovery(owner_identity=identity, reason=reason),
                end=time.monotonic() + _ERROR_SECONDS,
                guard=lambda head: self._guard_recovery(head, identity),
            )
        except Exception:
            return

    def _guard_recovery(self, head: RuntimeControlHead, identity: RuntimeOwnerIdentity) -> None:
        self._check_boundary(identity)
        if (
            head.owner is None
            or head.owner.identity != identity
            or head.owner.state not in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED")
        ):
            raise FixtureOwnerError("owner state cannot be marked for recovery")


class FixtureOwnerController:
    """Inspect and operate the fixed fixture-mode Runtime control journal."""

    def __init__(
        self, state_root: Path, runtime_id: str, *, fixture_test_only: bool = False
    ) -> None:
        if type(fixture_test_only) is not bool or fixture_test_only is not True:
            raise FixtureOwnerInvalidInput("fixture_test_only must be True")
        if not isinstance(state_root, Path):
            raise FixtureOwnerInvalidInput("state_root must be a pathlib.Path")
        try:
            valid_id = _ID.validate_python(runtime_id)
        except (ValidationError, TypeError, ValueError) as error:
            raise FixtureOwnerInvalidInput("runtime_id is invalid") from error
        self._resources = open_fixture_runtime_resources(
            state_root, valid_id, fixture_test_only=True
        )
        self._root = state_root
        self._runtime_id = valid_id
        self._children: list[subprocess.Popen[bytes]] = []
        self._transition_hook: (
            Callable[[RuntimeControlOperation, str, RuntimeControlReceipt | None], None] | None
        ) = None

    def inspect(self) -> FixtureOwnerInspection:
        return self._inspection(None)

    def start(self, command: RuntimeCommand | object) -> FixtureOwnerCommandResult:
        valid = _validate_command(command, "START", self._runtime_id)
        return self._command(valid)

    def stop(self, command: RuntimeCommand | object) -> FixtureOwnerCommandResult:
        valid = _validate_command(command, "STOP", self._runtime_id)
        return self._command(valid)

    def _inspection(
        self, end: float | None, *, head: RuntimeControlHead | None = None
    ) -> FixtureOwnerInspection:
        self._budget(end)
        self._resources.validate()
        self._prune_children()
        if head is None:
            head = self._resources.control.get_head()
        process = None
        if head.owner is not None:
            self._budget(end)
            try:
                process = observe_process(head.owner.process)
            except LocalProcessObservationError:
                process = ProcessObservation(
                    requested_identity=head.owner.process,
                    observed_at=datetime.now(UTC),
                    status="UNKNOWN",
                    diagnostic="process observation is unavailable",
                )
        self._budget(end)
        lock_status: LockStatus
        try:
            with LocalOwnerLock(self._root):
                lock_status = "AVAILABLE"
        except LocalOwnerLockContended:
            lock_status = "CONTENDED"
        except LocalOwnerError:
            lock_status = "UNKNOWN"
        self._budget(end)
        self._resources.validate()
        return FixtureOwnerInspection(
            observed_at=datetime.now(UTC),
            head=head,
            process=process,
            lock_status=lock_status,
        )

    def _command(self, command: RuntimeCommand) -> FixtureOwnerCommandResult:
        self._prune_children()
        entered = time.monotonic()
        wall_now = datetime.now(UTC)
        registration_end = entered + _REGISTER_SECONDS
        command_end = min(
            entered + _COMMAND_SECONDS,
            entered + max(0.0, (command.deadline - wall_now).total_seconds()),
        )
        receipt = self._mutate(RegisterCommand(command=command), end=registration_end)
        self._resources.validate()
        current = self._resources.control.get_command(command.command_id)
        if current is None:
            raise FixtureOwnerError("registered command is unavailable")
        spawned = False
        if (
            command.operation == "START"
            and current.outcome == "PENDING"
            and not _command_bound(self._resources.control.get_head(), current)
            and time.monotonic() < command_end
        ):
            try:
                self._launch(command, command_end)
                spawned = True
            except _CommandBudgetExpired:
                pass
        try:
            while time.monotonic() < command_end:
                self._budget(command_end, command_budget=True)
                self._resources.validate()
                current = self._resources.control.get_command(command.command_id)
                if current is None:
                    raise FixtureOwnerError("registered command is unavailable")
                if current.outcome != "PENDING":
                    break
                _sleep_bounded(command_end)
        except _CommandBudgetExpired:
            pass
        return self._final_result(command, receipt, spawned)

    def _launch(self, command: RuntimeCommand, command_end: float) -> None:
        _require_supported_environment()
        self._budget(command_end, command_budget=True)
        self._resources.validate()
        fingerprint = _resource_fingerprint(self._resources)
        self._resources.validate()
        argv = [
            sys.executable,
            "-I",
            "-m",
            _OWNER_MODULE,
            "--state-root",
            str(self._root),
            "--runtime-id",
            self._runtime_id,
            "--command-id",
            command.command_id,
            "--resource-identity-sha256",
            fingerprint,
        ]
        self._budget(command_end, command_budget=True)
        try:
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
        except Exception as error:
            raise FixtureOwnerSpawnError(
                "START intent is registered but the fixture owner could not be spawned"
            ) from error
        self._children.append(child)

    def _final_result(
        self,
        request: RuntimeCommand,
        registration: RuntimeControlReceipt,
        spawned: bool,
    ) -> FixtureOwnerCommandResult:
        end = time.monotonic() + _FINAL_READ_SECONDS
        self._budget(end)
        current = self._resources.control.get_command(request.command_id)
        if current is None:
            raise FixtureOwnerError("registered command is unavailable")
        self._budget(end)
        head = self._resources.control.get_head()
        inspection = self._inspection(end, head=head)
        return FixtureOwnerCommandResult(
            command=current,
            registration_receipt=registration,
            inspection=inspection,
            wait_status="RESOLVED" if current.outcome != "PENDING" else "TIMED_OUT",
            spawned_candidate=spawned,
        )

    def _mutate(
        self,
        operation: RuntimeControlOperation,
        *,
        end: float,
    ) -> RuntimeControlReceipt:
        return _OwnerCandidate(self._resources, lambda: False, None)._mutate(operation, end=end)

    def _budget(self, end: float | None, *, command_budget: bool = False) -> None:
        if end is None:
            return
        if time.monotonic() >= end:
            if command_budget:
                raise _CommandBudgetExpired
            raise FixtureOwnerError("fixture owner operation budget expired")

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


def _validate_command(value: object, operation: str, runtime_id: str) -> RuntimeCommand:
    try:
        if isinstance(value, RuntimeCommand):
            data: object = value.model_dump(mode="python", warnings=False)
        else:
            data = value
        command = RuntimeCommand.model_validate(data, strict=True)
    except (ValidationError, ValueError, TypeError, AttributeError) as error:
        raise FixtureOwnerInvalidInput("Runtime command is invalid") from error
    if command.operation != operation or command.runtime_id != runtime_id:
        raise FixtureOwnerInvalidInput("Runtime command operation or identity does not match")
    return command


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


def _resource_fingerprint(resources: FixtureRuntimeResources) -> str:
    identities = {
        name: [identity[0], identity[1]] for name, identity in resources._identities.items()
    }
    payload = {
        "identities": identities,
        "runtime_id": resources.runtime_id,
        "state_root": str(resources.state_root),
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _new_write_id() -> str:
    return f"write.{uuid.uuid4().hex}"


def _end_at(deadline: datetime) -> float:
    """Monotonic end of a budget bounded by an absolute command deadline."""
    return time.monotonic() + max(0.0, (deadline - datetime.now(UTC)).total_seconds())


def _sleep_bounded(end: float | None) -> None:
    if end is None:
        time.sleep(_BUSY_TIMEOUT)
        return
    remaining = end - time.monotonic()
    if remaining > 0:
        time.sleep(min(_BUSY_TIMEOUT, remaining))


def _require_supported_environment() -> None:
    if sys.version_info[:2] != (3, 13):
        raise FixtureOwnerInvalidInput("fixture owner requires supported Python 3.13")
    try:
        distribution("agent-harness")
    except PackageNotFoundError as error:
        raise FixtureOwnerInvalidInput(
            "fixture owner requires an installed agent-harness distribution"
        ) from error


def _internal_main(
    state_root: Path,
    runtime_id: str,
    command_id: str,
    expected_fingerprint: str,
    signal_pending: Callable[[], bool],
    transition_hook: Callable[[RuntimeControlOperation, str, RuntimeControlReceipt | None], None]
    | None = None,
) -> int:
    resources = open_fixture_runtime_resources(state_root, runtime_id, fixture_test_only=True)
    if _resource_fingerprint(resources) != expected_fingerprint:
        return 2
    candidate = _OwnerCandidate(resources, signal_pending, transition_hook)
    return candidate.run(command_id)


def main(argv: list[str] | None = None) -> int:
    signal_seen = False

    def mark_signal(signum: int, frame: object) -> None:
        nonlocal signal_seen
        signal_seen = True

    signal.signal(signal.SIGTERM, mark_signal)
    signal.signal(signal.SIGINT, mark_signal)
    values = sys.argv[1:] if argv is None else argv
    expected_flags = (
        "--state-root",
        "--runtime-id",
        "--command-id",
        "--resource-identity-sha256",
    )
    if len(values) != 8 or tuple(values[::2]) != expected_flags:
        return 2
    root_value, runtime_id, command_id, fingerprint = values[1::2]
    try:
        _require_supported_environment()
        if not _HEX_DIGEST.fullmatch(fingerprint):
            return 2
        if _ID.validate_python(runtime_id) != runtime_id:
            return 2
        if _ID.validate_python(command_id) != command_id:
            return 2
        root = Path(root_value)
        if not root.is_absolute():
            return 2
        return _internal_main(root, runtime_id, command_id, fingerprint, lambda: signal_seen)
    except Exception:
        return 2


_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    raise SystemExit(main())
