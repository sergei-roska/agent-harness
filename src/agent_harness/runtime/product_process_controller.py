"""Fake-only parent controller for one Product Runtime process generation."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.runtime import (
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime.local import (
    LocalOwnerError,
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalProcessObservationError,
    ProcessObservation,
    observe_process,
)
from agent_harness.runtime.product_control import (
    ProductRuntimeCommandError,
    ProductRuntimeCommandService,
)
from agent_harness.runtime.product_launch_binding import ProductRuntimeLaunchBinding
from agent_harness.state.runtime_control import RuntimeControlHead, RuntimeControlReceipt

_REGISTER_SECONDS = 1.0
_COMMAND_SECONDS = 5.0
_FINAL_READ_SECONDS = 0.5
_POLL_SECONDS = 0.05
_MAX_CHILD_CANDIDATES = 16
_ID = TypeAdapter(OpaqueId)
_CHILD_LOG_DIRECTORY = "child-logs"
_CHILD_LOG_TAIL_BYTES = 16_384
_CHILD_LOG_TAIL_LINES = 10
_CHILD_LOG_LINE_CHARS = 300


def _is_live_composition(composition: object | None) -> bool:
    from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

    return type(composition) is ProductLiveCodexComposition


def _selected_execution_basis(composition: object | None) -> str:
    if composition is None:
        return "FIXED_FAKE_V1"
    from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
    from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
    from agent_harness.runtime.product_systemd_fake_composition import (
        ProductSystemdFakeComposition,
    )

    if type(composition) in (ProductOfflineComposition, ProductLiveCodexComposition):
        return "CODEX_PROCESS_BOUND_V1"
    if type(composition) is ProductSystemdFakeComposition:
        return "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
    return "UNSUPPORTED"


LockStatus = Literal["AVAILABLE", "CONTENDED", "UNKNOWN"]
WaitStatus = Literal["RESOLVED", "TIMED_OUT"]


class ProductRuntimeProcessControllerError(Exception):
    """The Product Runtime controller cannot safely complete an operation."""


class ProductRuntimeProcessControllerInvalidInput(ProductRuntimeProcessControllerError):
    """A command, Runtime ID, or root input is invalid."""


class _LaunchBudgetExpired(Exception):
    """The immutable START deadline expired before child process creation."""


class ProductRuntimeProcessInspection(ContractModel):
    """Non-atomic read-only Runtime, command, process, and lock observation."""

    observed_at: AwareUtcTimestamp
    status: Literal["KNOWN", "UNKNOWN"]
    head: RuntimeControlHead | None
    command: RuntimeCommandRecord | None
    process: ProcessObservation | None
    lock_status: LockStatus
    child_log_path: str | None = None


class ProductRuntimeProcessCommandResult(ContractModel):
    """Latest command observation plus this call's immutable registration receipt."""

    command: RuntimeCommandRecord | None
    registration_receipt: RuntimeControlReceipt | None
    inspection: ProductRuntimeProcessInspection
    wait_status: WaitStatus
    spawned_candidate: bool
    child_exit_code: int | None = None
    child_log_path: str | None = None
    child_start_exit_code: int | None = None
    child_diagnostic_tail: list[str] | None = None


@dataclass
class _Candidate:
    command_id: str
    process: subprocess.Popen[bytes]


class ProductRuntimeProcessController:
    """Register and observe Product commands without owning child lifecycle authority."""

    def __init__(
        self,
        state_root: Path,
        runtime_id: str,
        *,
        _offline_composition: object | None = None,
    ) -> None:
        if not isinstance(state_root, Path):
            raise ProductRuntimeProcessControllerInvalidInput("state_root must be a pathlib.Path")
        try:
            if _offline_composition is not None:
                from agent_harness.runtime.product_live_composition import (
                    ProductLiveCodexComposition,
                )
                from agent_harness.runtime.product_offline_composition import (
                    ProductOfflineComposition,
                )
                from agent_harness.runtime.product_systemd_fake_composition import (
                    ProductSystemdFakeComposition,
                )

                if type(_offline_composition) not in (
                    ProductOfflineComposition,
                    ProductSystemdFakeComposition,
                    ProductLiveCodexComposition,
                ):
                    raise ValueError("offline test composition is invalid")
            valid_runtime_id = _ID.validate_python(runtime_id)
            self._service = ProductRuntimeCommandService(state_root, valid_runtime_id)
            self._service.pin_launch_binding()
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductRuntimeProcessControllerInvalidInput(
                "controller inputs are invalid"
            ) from error
        except ProductRuntimeCommandError as error:
            raise ProductRuntimeProcessControllerError(
                "Product Runtime control resources are unavailable"
            ) from error
        self._root = state_root
        self._runtime_id = valid_runtime_id
        self._offline_composition = _offline_composition
        self._candidates: list[_Candidate] = []
        self._owned_children: dict[tuple[str, int, str], subprocess.Popen[bytes]] = {}

    def start(self, command: RuntimeCommand | object) -> ProductRuntimeProcessCommandResult:
        """Register START and observe the exact command and child within fixed bounds."""
        valid = self._validate_command(command, "START")
        entered = time.monotonic()
        registration_end = entered + _REGISTER_SECONDS
        command_end = min(entered + _COMMAND_SECONDS, _deadline_monotonic(valid, entered))
        registration = self._register(valid, registration_end)
        current = self._read_command(valid.command_id)
        if current is None:
            return self._result(registration, valid.command_id, "TIMED_OUT", False)
        if current.command.execution_basis != _selected_execution_basis(self._offline_composition):
            return self._result(registration, valid.command_id, "RESOLVED", False)
        valid = current.command
        if current.outcome not in ("PENDING", "SUCCEEDED"):
            return self._result(
                registration,
                valid.command_id,
                "RESOLVED",
                False,
                end=time.monotonic() + _FINAL_READ_SECONDS,
            )

        spawned = False
        candidate: subprocess.Popen[bytes] | None = None
        inspection = self.inspect(valid.command_id)
        if time.monotonic() < command_end and self._can_launch(valid, current, inspection):
            candidate = self._live_candidate(valid.command_id)
            if candidate is None and len(self._candidates) < _MAX_CHILD_CANDIDATES:
                try:
                    binding = self._service.pin_launch_binding(start_command_id=valid.command_id)
                    _require_launch_budget(command_end)
                    candidate = self._launch(valid, binding, command_end)
                    spawned = candidate is not None
                except _LaunchBudgetExpired:
                    candidate = None
                except (ProductRuntimeCommandError, OSError, ValueError, PackageNotFoundError):
                    candidate = None

        while time.monotonic() < command_end:
            inspection = self.inspect(valid.command_id)
            if inspection.status == "UNKNOWN":
                break
            record = inspection.command
            if record is not None and record.outcome != "PENDING":
                if self._start_succeeded(valid, inspection):
                    return self._with_child(
                        self._command_result(registration, inspection, "RESOLVED", spawned),
                        valid.command_id,
                        candidate,
                    )
                if record.outcome != "SUCCEEDED":
                    return self._with_child(
                        self._command_result(registration, inspection, "RESOLVED", spawned),
                        valid.command_id,
                        candidate,
                    )
            if self._start_succeeded(valid, inspection):
                return self._with_child(
                    self._command_result(registration, inspection, "RESOLVED", spawned),
                    valid.command_id,
                    candidate,
                )
            if candidate is not None and candidate.poll() is not None:
                self._reap(candidate)
            _sleep_bounded(command_end)

        return self._with_child(
            self._result(
                registration,
                valid.command_id,
                "TIMED_OUT",
                spawned,
                end=time.monotonic() + _FINAL_READ_SECONDS,
            ),
            valid.command_id,
            candidate,
        )

    def stop(self, command: RuntimeCommand | object) -> ProductRuntimeProcessCommandResult:
        """Register STOP and observe child exit, STOPPED, process, and released lock."""
        valid = self._validate_command(command, "STOP")
        entered = time.monotonic()
        registration_end = entered + _REGISTER_SECONDS
        command_end = min(entered + _COMMAND_SECONDS, _deadline_monotonic(valid, entered))
        registration = self._register(valid, registration_end)
        current = self._read_command(valid.command_id)
        if current is None:
            return self._result(registration, valid.command_id, "TIMED_OUT", False)
        if current.outcome not in ("PENDING", "SUCCEEDED"):
            return self._result(
                registration,
                valid.command_id,
                "RESOLVED",
                False,
                end=time.monotonic() + _FINAL_READ_SECONDS,
            )

        while time.monotonic() < command_end:
            inspection = self.inspect(valid.command_id)
            if inspection.status == "UNKNOWN":
                break
            record = inspection.command
            if record is not None and record.outcome != "PENDING":
                if self._stop_succeeded(valid, inspection):
                    result = self._command_result(registration, inspection, "RESOLVED", False)
                    self._forget_owner_child(inspection)
                    return result
                if record.outcome != "SUCCEEDED":
                    return self._command_result(registration, inspection, "RESOLVED", False)
            if self._stop_succeeded(valid, inspection):
                result = self._command_result(registration, inspection, "RESOLVED", False)
                self._forget_owner_child(inspection)
                return result
            _sleep_bounded(command_end)
        return self._result(
            registration,
            valid.command_id,
            "TIMED_OUT",
            False,
            end=time.monotonic() + _FINAL_READ_SECONDS,
        )

    def inspect(self, command_id: str | None = None) -> ProductRuntimeProcessInspection:
        """Read the exact control head, optional command, process identity, and lock status."""
        if command_id is not None:
            try:
                command_id = _ID.validate_python(command_id)
            except (ValidationError, TypeError) as error:
                raise ProductRuntimeProcessControllerInvalidInput(
                    "command_id is invalid"
                ) from error
        try:
            head = self._service.get_head()
            command = None if command_id is None else self._service.get_command(command_id)
        except ProductRuntimeCommandError:
            return self._unknown_inspection()

        process = self._observe_owner(head)
        lock_status = self._observe_lock()
        if command is not None and command.command.operation == "START":
            self._bind_owner_child(command, head, process)
        elif head.start_command is not None:
            start_record = self._read_command(head.start_command.command.command_id)
            if start_record is not None:
                self._bind_owner_child(start_record, head, process)
        self._reap_children()
        start = (
            command
            if command is not None and command.command.operation == "START"
            else head.start_command
        )
        log_path = None if start is None else self._child_log_path(start.command.command_id)
        return ProductRuntimeProcessInspection(
            observed_at=datetime.now(UTC),
            status=(
                "UNKNOWN"
                if process is not None and process.status == "UNKNOWN" or lock_status == "UNKNOWN"
                else "KNOWN"
            ),
            head=head,
            command=command,
            process=process,
            lock_status=lock_status,
            child_log_path=(str(log_path) if log_path is not None and log_path.is_file() else None),
        )

    def _validate_command(self, value: RuntimeCommand | object, operation: str) -> RuntimeCommand:
        try:
            data = value.model_dump() if isinstance(value, RuntimeCommand) else value
            command = RuntimeCommand.model_validate(data)
        except (ValidationError, ValueError, TypeError, AttributeError) as error:
            raise ProductRuntimeProcessControllerInvalidInput(
                "Runtime command is invalid"
            ) from error
        if command.operation != operation or command.runtime_id != self._runtime_id:
            raise ProductRuntimeProcessControllerInvalidInput(
                "Runtime command operation or identity does not match"
            )
        return command

    def _register(self, command: RuntimeCommand, registration_end: float) -> RuntimeControlReceipt:
        if time.monotonic() >= registration_end:
            raise ProductRuntimeProcessControllerError("command registration budget expired")
        try:
            if self._offline_composition is None or command.operation != "START":
                receipt = self._service.register(command)
            elif _selected_execution_basis(self._offline_composition) == (
                "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
            ):
                receipt = self._service.register_systemd_test_start(
                    command, composition=self._offline_composition
                )
            elif _is_live_composition(self._offline_composition):
                receipt = self._service.register_live_start(
                    command, composition=self._offline_composition
                )
            else:
                receipt = self._service.register_offline_test_start(
                    command, composition=self._offline_composition
                )
        except ProductRuntimeCommandError as error:
            raise ProductRuntimeProcessControllerError(
                "Runtime command registration is unresolved"
            ) from error
        return receipt

    def _read_command(self, command_id: str) -> RuntimeCommandRecord | None:
        try:
            return self._service.get_command(command_id)
        except ProductRuntimeCommandError:
            return None

    def _read_head(self) -> RuntimeControlHead | None:
        try:
            return self._service.get_head()
        except ProductRuntimeCommandError:
            return None

    def _result(
        self,
        receipt: RuntimeControlReceipt,
        command_id: str,
        wait_status: WaitStatus,
        spawned: bool,
        *,
        end: float | None = None,
    ) -> ProductRuntimeProcessCommandResult:
        if end is not None and time.monotonic() >= end:
            return ProductRuntimeProcessCommandResult(
                command=None,
                registration_receipt=receipt,
                inspection=self._unknown_inspection(),
                wait_status=wait_status,
                spawned_candidate=spawned,
            )
        inspection = self.inspect(command_id)
        return self._command_result(receipt, inspection, wait_status, spawned)

    def _command_result(
        self,
        receipt: RuntimeControlReceipt,
        inspection: ProductRuntimeProcessInspection,
        wait_status: WaitStatus,
        spawned: bool,
    ) -> ProductRuntimeProcessCommandResult:
        exit_code = self._exit_code_for_stop(inspection)
        return ProductRuntimeProcessCommandResult(
            command=inspection.command,
            registration_receipt=receipt,
            inspection=inspection,
            wait_status=wait_status,
            spawned_candidate=spawned,
            child_exit_code=exit_code,
        )

    def _launch(
        self,
        command: RuntimeCommand,
        binding: ProductRuntimeLaunchBinding,
        command_end: float,
    ) -> subprocess.Popen[bytes]:
        _require_installed_runtime()
        _require_launch_budget(command_end)
        if (
            command.execution_basis is None
            or binding.execution_basis != command.execution_basis
            or binding.execution_basis != _selected_execution_basis(self._offline_composition)
        ):
            raise ProductRuntimeProcessControllerError(
                "child launch basis does not match a fixed-fake pending START"
            )
        child_module = (
            "agent_harness.runtime.product_owner_process"
            if binding.execution_basis == "FIXED_FAKE_V1"
            else (
                "agent_harness.runtime.product_systemd_test_owner_process"
                if binding.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
                else (
                    "agent_harness.runtime.product_live_owner_process"
                    if _is_live_composition(self._offline_composition)
                    else "agent_harness.runtime.product_offline_owner_process"
                )
            )
        )
        if binding.execution_basis in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ):
            if self._offline_composition is None:
                raise ProductRuntimeProcessControllerError(
                    "process-bound START requires a private offline composition"
                )
            try:
                cast(Any, self._offline_composition).validate_service(self._service, command)
            except Exception as error:
                raise ProductRuntimeProcessControllerError(
                    "private offline composition pins changed before child launch"
                ) from error
        argv = [
            sys.executable,
            "-I",
            "-m",
            child_module,
            "--state-root",
            str(self._root),
            "--runtime-id",
            self._runtime_id,
            "--start-command-id",
            command.command_id,
            "--root-device",
            str(binding.root_device),
            "--root-inode",
            str(binding.root_inode),
            "--manifest-device",
            str(binding.manifest_device),
            "--manifest-inode",
            str(binding.manifest_inode),
            "--manifest-sha256",
            binding.manifest_sha256,
            "--control-device",
            str(binding.control_device),
            "--control-inode",
            str(binding.control_inode),
            "--resource-digest",
            binding.resource_digest,
            "--provider-runtime-digest",
            binding.provider_runtime_digest,
            "--execution-basis",
            binding.execution_basis,
        ]
        _require_launch_budget(command_end)
        log_fd = self._open_child_log(command.command_id)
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
                stderr=log_fd,
            )
        finally:
            os.close(log_fd)
        self._candidates.append(_Candidate(command.command_id, child))
        return child

    def _child_log_path(self, command_id: str) -> Path:
        return self._root / _CHILD_LOG_DIRECTORY / f"{command_id}.log"

    def _open_child_log(self, command_id: str) -> int:
        directory = self._root / _CHILD_LOG_DIRECTORY
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        else:
            os.chmod(directory, 0o700)
        info = directory.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
        ):
            raise OSError("child log directory metadata is unsafe")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self._child_log_path(command_id), flags, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1
            ):
                raise OSError("child log file metadata is unsafe")
        except BaseException:
            os.close(fd)
            raise
        return fd

    def _with_child(
        self,
        result: ProductRuntimeProcessCommandResult,
        command_id: str,
        candidate: subprocess.Popen[bytes] | None,
    ) -> ProductRuntimeProcessCommandResult:
        if candidate is None:
            return result
        exit_code = candidate.poll()
        log_path = self._child_log_path(command_id)
        tail = (
            _read_child_diagnostic_tail(log_path)
            if exit_code is not None and exit_code != 0
            else None
        )
        return result.model_copy(
            update={
                "child_log_path": str(log_path),
                "child_start_exit_code": exit_code,
                "child_diagnostic_tail": tail,
            }
        )

    def _can_launch(
        self,
        command: RuntimeCommand,
        current: RuntimeCommandRecord,
        inspection: ProductRuntimeProcessInspection,
    ) -> bool:
        head = inspection.head
        process = inspection.process
        if (
            inspection.status != "KNOWN"
            or current.outcome != "PENDING"
            or current.command != command
            or inspection.command != current
            or command.execution_basis != _selected_execution_basis(self._offline_composition)
            or head is None
            or head.runtime_id != self._runtime_id
            or head.last_generation != command.target_generation
            or inspection.lock_status != "AVAILABLE"
        ):
            return False

        if head.owner is None:
            return bool(
                process is None
                and not head.recovery_only
                and head.start_command is None
                and head.stop_command is None
            )

        owner = head.owner
        if (
            owner.identity.runtime_id != self._runtime_id
            or owner.identity.generation != head.last_generation
            or process is None
            or process.requested_identity != owner.process
            or process.status not in ("ABSENT", "DIFFERENT_IDENTITY")
        ):
            return False

        if head.recovery_only and owner.state not in ("FAILED", "RECOVERY_REQUIRED"):
            return False

        if owner.state in ("STOPPED", "FAILED"):
            if owner.state == "STOPPED" or not head.recovery_only:
                return head.start_command is None and head.stop_command is None
            if head.start_command is not None and not _is_prior_start(
                head.start_command, owner.identity
            ):
                return False
            if head.stop_command is not None and not _is_prior_stop(
                head.stop_command, owner.identity
            ):
                return False
            return True

        if owner.state not in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED"):
            return False
        return (
            head.start_command is None or _is_prior_start(head.start_command, owner.identity)
        ) and (head.stop_command is None or _is_prior_stop(head.stop_command, owner.identity))

    def _live_candidate(self, command_id: str) -> subprocess.Popen[bytes] | None:
        for candidate in self._candidates:
            if candidate.command_id == command_id and candidate.process.poll() is None:
                return candidate.process
        return None

    def _bind_owner_child(
        self,
        start_record: RuntimeCommandRecord,
        head: RuntimeControlHead,
        process: ProcessObservation | None,
    ) -> None:
        if (
            start_record.command.operation != "START"
            or start_record.outcome != "SUCCEEDED"
            or start_record.runtime_state != "RUNNING"
            or start_record.acknowledged_by is None
            or head.owner is None
            or head.owner.state != "RUNNING"
            or head.owner.identity != start_record.acknowledged_by
            or process is None
            or process.status != "MATCH"
            or process.observed_identity != head.owner.process
        ):
            return
        for candidate in self._candidates:
            if (
                candidate.command_id == start_record.command.command_id
                and candidate.process.pid == head.owner.process.pid
            ):
                self._owned_children[_identity_key(head.owner.identity)] = candidate.process
                return

    def _observe_owner(self, head: RuntimeControlHead) -> ProcessObservation | None:
        if head.owner is None:
            return None
        try:
            return observe_process(head.owner.process)
        except (LocalProcessObservationError, ValueError, TypeError):
            return ProcessObservation(
                requested_identity=head.owner.process,
                observed_at=datetime.now(UTC),
                status="UNKNOWN",
                diagnostic="process observation is unavailable",
            )

    def _observe_lock(self) -> LockStatus:
        try:
            lease = LocalOwnerLock(self._root, existing_only=True).acquire()
        except LocalOwnerLockContended:
            return "CONTENDED"
        except (LocalOwnerError, OSError, ValueError):
            return "UNKNOWN"
        try:
            return "AVAILABLE"
        finally:
            try:
                lease.close()
            except LocalOwnerError:
                return "UNKNOWN"

    def _unknown_inspection(self) -> ProductRuntimeProcessInspection:
        return ProductRuntimeProcessInspection(
            observed_at=datetime.now(UTC),
            status="UNKNOWN",
            head=None,
            command=None,
            process=None,
            lock_status="UNKNOWN",
        )

    def _reap_children(self) -> None:
        active: list[_Candidate] = []
        for candidate in self._candidates:
            if candidate.process.poll() is not None:
                try:
                    candidate.process.wait(timeout=0)
                except subprocess.TimeoutExpired:
                    pass
            else:
                active.append(candidate)
        self._candidates = active

    def _reap(self, process: subprocess.Popen[bytes]) -> None:
        try:
            process.wait(timeout=0)
        except subprocess.TimeoutExpired:
            pass

    def _forget_owner_child(self, inspection: ProductRuntimeProcessInspection) -> None:
        record = inspection.command
        if record is not None and record.acknowledged_by is not None:
            child = self._owned_children.pop(_identity_key(record.acknowledged_by), None)
            if child is not None:
                try:
                    child.wait(timeout=0)
                except subprocess.TimeoutExpired:
                    pass

    def _exit_code_for_stop(self, inspection: ProductRuntimeProcessInspection) -> int | None:
        record = inspection.command
        if record is None or record.command.operation != "STOP" or record.acknowledged_by is None:
            return None
        child = self._owned_children.get(_identity_key(record.acknowledged_by))
        if child is None:
            return None
        exit_code = child.poll()
        if exit_code is not None:
            try:
                return child.wait(timeout=0)
            except subprocess.TimeoutExpired:
                return None
        return None

    def _start_succeeded(
        self,
        command: RuntimeCommand,
        inspection: ProductRuntimeProcessInspection,
    ) -> bool:
        record = inspection.command
        head = inspection.head
        process = inspection.process
        return bool(
            inspection.status == "KNOWN"
            and record is not None
            and record.command == command
            and record.outcome == "SUCCEEDED"
            and record.runtime_state == "RUNNING"
            and record.acknowledged_by is not None
            and head is not None
            and head.runtime_id == self._runtime_id
            and not head.recovery_only
            and head.owner is not None
            and head.owner.identity == record.acknowledged_by
            and head.owner.state == "RUNNING"
            and process is not None
            and process.status == "MATCH"
            and process.observed_identity == head.owner.process
            and inspection.lock_status == "CONTENDED"
        )

    def _stop_succeeded(
        self,
        command: RuntimeCommand,
        inspection: ProductRuntimeProcessInspection,
    ) -> bool:
        record = inspection.command
        head = inspection.head
        if (
            inspection.status != "KNOWN"
            or record is None
            or record.command != command
            or record.outcome != "SUCCEEDED"
            or record.runtime_state != "STOPPED"
            or record.acknowledged_by is None
            or head is None
            or head.runtime_id != self._runtime_id
            or head.recovery_only
            or head.owner is None
            or head.owner.identity != record.acknowledged_by
            or head.owner.state != "STOPPED"
            or head.stop_command is not None
            or inspection.lock_status != "AVAILABLE"
        ):
            return False
        child = self._owned_children.get(_identity_key(record.acknowledged_by))
        if child is not None:
            return child.poll() is not None
        process = inspection.process
        return process is not None and process.status in ("ABSENT", "DIFFERENT_IDENTITY")


def _read_child_diagnostic_tail(path: Path) -> list[str] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            return None
        offset = max(0, info.st_size - _CHILD_LOG_TAIL_BYTES)
        handle.seek(offset)
        data = handle.read(_CHILD_LOG_TAIL_BYTES)
    lines = data.decode("utf-8", errors="replace").splitlines()
    if offset > 0:
        lines = lines[1:]
    return [line[:_CHILD_LOG_LINE_CHARS] for line in lines[-_CHILD_LOG_TAIL_LINES:]]


def _identity_key(identity: RuntimeOwnerIdentity) -> tuple[str, int, str]:
    return (identity.runtime_id, identity.generation, identity.owner_token)


def _is_prior_start(record: RuntimeCommandRecord, owner: RuntimeOwnerIdentity) -> bool:
    command = record.command
    return bool(
        command.operation == "START"
        and command.runtime_id == owner.runtime_id
        and command.target_generation == owner.generation - 1
        and (record.acknowledged_by is None or record.acknowledged_by == owner)
    )


def _is_prior_stop(record: RuntimeCommandRecord, owner: RuntimeOwnerIdentity) -> bool:
    command = record.command
    return bool(
        command.operation == "STOP"
        and command.runtime_id == owner.runtime_id
        and command.target_generation == owner.generation
        and (record.acknowledged_by is None or record.acknowledged_by == owner)
    )


def _deadline_monotonic(command: RuntimeCommand, entered: float) -> float:
    remaining = (command.deadline - datetime.now(UTC)).total_seconds()
    return entered + max(0.0, remaining)


def _require_launch_budget(command_end: float) -> None:
    if time.monotonic() >= command_end:
        raise _LaunchBudgetExpired


def _sleep_bounded(end: float) -> None:
    remaining = end - time.monotonic()
    if remaining > 0:
        time.sleep(min(_POLL_SECONDS, remaining))


def _require_installed_runtime() -> None:
    if sys.version_info[:2] != (3, 13):
        raise ProductRuntimeProcessControllerError(
            "child launch requires the supported Python runtime"
        )
    try:
        distribution("agent-harness")
    except PackageNotFoundError as error:
        raise ProductRuntimeProcessControllerError(
            "child launch requires the installed agent-harness package"
        ) from error


__all__ = [
    "ProductRuntimeProcessCommandResult",
    "ProductRuntimeProcessController",
    "ProductRuntimeProcessControllerError",
    "ProductRuntimeProcessControllerInvalidInput",
    "ProductRuntimeProcessInspection",
]
