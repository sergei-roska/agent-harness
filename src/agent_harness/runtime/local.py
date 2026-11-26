"""Local Linux owner-lock and process-identity observations."""

from __future__ import annotations

import errno
import fcntl
import os
import re
import stat
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel
from agent_harness.contracts.runtime import LocalProcessIdentity

_OWNER_LOCK_NAME = "runtime-owner.lock"
_BOOT_ID_PATH = Path("/proc/sys/kernel/random/boot_id")
_PROC_ROOT = Path("/proc")
_MAX_BOOT_ID_BYTES = 128
_MAX_STAT_BYTES = 8192
_PROCESS_STATES = ("R", "S", "D", "Z", "T", "t", "X", "x", "K", "W", "P", "I")


class LocalOwnerError(Exception):
    """Base error for local owner primitives."""


class LocalOwnerLockContended(LocalOwnerError):
    """The fixed owner lock is held by another process."""


class LocalOwnerUnavailable(LocalOwnerError):
    """The local operating system could not perform the requested operation."""


class LocalOwnerPathError(LocalOwnerError):
    """The explicit state root or fixed lock path is invalid or has changed."""


class LocalProcessObservationError(LocalOwnerError):
    """A current process identity could not be read as complete valid evidence."""


_ProcessState = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z]$")]
_Diagnostic = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=160),
]


class ProcessObservation(ContractModel):
    """One bounded read-only observation of a requested Linux process identity."""

    requested_identity: LocalProcessIdentity
    observed_at: AwareUtcTimestamp
    status: Literal["MATCH", "DIFFERENT_IDENTITY", "ABSENT", "UNKNOWN"]
    observed_identity: LocalProcessIdentity | None = None
    process_state: _ProcessState | None = None
    diagnostic: _Diagnostic | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> ProcessObservation:
        if self.status == "MATCH":
            if (
                self.observed_identity != self.requested_identity
                or self.process_state is None
                or self.process_state not in _PROCESS_STATES
                or self.diagnostic is not None
            ):
                raise ValueError("MATCH requires the exact process identity and state")
        elif self.status == "DIFFERENT_IDENTITY":
            if (
                self.observed_identity is None
                or self.observed_identity == self.requested_identity
                or self.process_state is None
                or self.process_state not in _PROCESS_STATES
                or self.diagnostic is not None
            ):
                raise ValueError("DIFFERENT_IDENTITY requires distinct observed identity evidence")
        elif self.status == "ABSENT":
            if any(
                value is not None
                for value in (self.observed_identity, self.process_state, self.diagnostic)
            ):
                raise ValueError("ABSENT cannot contain process data or a diagnostic")
        elif self.status == "UNKNOWN":
            if self.diagnostic is None or not self.diagnostic.strip():
                raise ValueError("UNKNOWN requires a sanitized diagnostic")
        if self.process_state is not None and self.process_state not in _PROCESS_STATES:
            raise ValueError("process_state is not a supported Linux stat state")
        return self


class LocalOwnerLock:
    """Context-managed non-inheritable lease on the fixed state-root owner lock."""

    def __init__(self, state_root: Path, *, existing_only: bool = False) -> None:
        if not isinstance(state_root, Path):
            raise TypeError("state_root must be a pathlib.Path")
        if type(existing_only) is not bool:
            raise TypeError("existing_only must be a bool")
        self._state_root = state_root
        self._existing_only = existing_only
        self._root_fd: int | None = None
        self._lock_fd: int | None = None
        self._root_identity: tuple[int, int] | None = None
        self._lock_identity: tuple[int, int] | None = None

    def __enter__(self) -> LocalOwnerLock:
        return self.acquire()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def acquire(self) -> LocalOwnerLock:
        if self._root_fd is not None or self._lock_fd is not None:
            raise RuntimeError("owner lock lease has already been acquired")
        self._validate_root_argument()
        root_fd: int | None = None
        lock_fd: int | None = None
        try:
            try:
                root_fd = os.open(
                    self._state_root,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW,
                )
            except OSError as error:
                self._raise_path_or_io(error, "state root cannot be opened")
            assert root_fd is not None
            try:
                root_info = os.fstat(root_fd)
            except OSError as error:
                raise LocalOwnerUnavailable("state root metadata is unavailable") from error
            self._validate_root_metadata(root_info)
            self._root_identity = (root_info.st_dev, root_info.st_ino)
            self._root_fd = root_fd
            root_fd = None
            assert self._root_fd is not None
            self._assert_root_path()

            try:
                prior_lock_info = os.stat(
                    _OWNER_LOCK_NAME, dir_fd=self._root_fd, follow_symlinks=False
                )
            except FileNotFoundError:
                prior_lock_info = None
            except OSError as error:
                self._raise_path_or_io(error, "owner lock path cannot be checked")
            if prior_lock_info is not None:
                self._validate_lock_metadata(prior_lock_info)
            elif self._existing_only:
                raise LocalOwnerPathError("owner lock is missing")
            try:
                flags = os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
                if not self._existing_only:
                    flags |= os.O_CREAT
                lock_fd = os.open(
                    _OWNER_LOCK_NAME,
                    flags,
                    0o600,
                    dir_fd=self._root_fd,
                )
            except OSError as error:
                self._raise_path_or_io(error, "owner lock cannot be opened")
            assert lock_fd is not None
            try:
                lock_info = os.fstat(lock_fd)
            except OSError as error:
                raise LocalOwnerUnavailable("owner lock metadata is unavailable") from error
            self._validate_lock_metadata(lock_info)
            self._lock_identity = (lock_info.st_dev, lock_info.st_ino)
            try:
                os.set_inheritable(lock_fd, False)
                inheritable = os.get_inheritable(lock_fd)
            except OSError as error:
                raise LocalOwnerUnavailable(
                    "owner lock inheritance could not be disabled"
                ) from error
            if inheritable:
                raise LocalOwnerUnavailable("owner lock descriptor is inheritable")
            self._lock_fd = lock_fd
            lock_fd = None
            assert self._lock_fd is not None
            self._assert_paths()
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EAGAIN):
                    raise LocalOwnerLockContended("owner lock is held") from error
                raise LocalOwnerUnavailable("owner lock acquisition failed") from error
            self._assert_paths()
            return self
        except Exception:
            cleanup_error: LocalOwnerUnavailable | None = None
            if lock_fd is not None:
                try:
                    self._close_descriptor(lock_fd)
                except LocalOwnerUnavailable as error:
                    cleanup_error = error
            try:
                self.close()
            except LocalOwnerUnavailable as error:
                cleanup_error = cleanup_error or error
            if cleanup_error is not None:
                raise cleanup_error from cleanup_error.__cause__
            raise
        finally:
            if root_fd is not None:
                self._close_descriptor(root_fd)

    def validate(self) -> None:
        """Recheck the open lease and its named root and lock paths."""
        if self._root_fd is None or self._lock_fd is None:
            raise LocalOwnerPathError("owner lock lease is not held")
        self._assert_paths()
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN):
                raise LocalOwnerLockContended("owner lock lease is no longer exclusive") from error
            raise LocalOwnerUnavailable("owner lock validation failed") from error
        self._assert_paths()

    def validate_for_root(self, expected_root: Path, expected_identity: tuple[int, int]) -> None:
        """Validate this held lease belongs to the expected root path and inode."""
        if not isinstance(expected_root, Path) or not expected_root.is_absolute():
            raise LocalOwnerPathError("expected state root must be an absolute path")
        if (
            not isinstance(expected_identity, tuple)
            or len(expected_identity) != 2
            or any(type(value) is not int or value < 0 for value in expected_identity)
        ):
            raise LocalOwnerPathError("expected state root identity is invalid")
        self.validate()
        if self._state_root != expected_root or self._root_identity != expected_identity:
            raise LocalOwnerPathError("owner lock lease does not match the expected state root")

    def close(self) -> None:
        """Close lease descriptors without changing or unlinking the lock file."""
        lock_fd, root_fd = self._lock_fd, self._root_fd
        self._lock_fd = None
        self._root_fd = None
        self._lock_identity = None
        self._root_identity = None
        failure: OSError | None = None
        for fd in (lock_fd, root_fd):
            if fd is None:
                continue
            try:
                os.close(fd)
            except OSError as error:
                failure = failure or error
        if failure is not None:
            raise LocalOwnerUnavailable("owner lock release failed") from failure

    @staticmethod
    def _close_descriptor(fd: int) -> None:
        try:
            os.close(fd)
        except OSError as error:
            raise LocalOwnerUnavailable("owner lock descriptor cleanup failed") from error

    def _validate_root_argument(self) -> None:
        if not self._state_root.is_absolute():
            raise LocalOwnerPathError("state root must be absolute")
        try:
            resolved = self._state_root.resolve(strict=True)
            info = self._state_root.lstat()
        except OSError as error:
            self._raise_path_or_io(error, "state root is unavailable")
        if resolved != self._state_root or stat.S_ISLNK(info.st_mode):
            raise LocalOwnerPathError("state root must be canonical and must not be a symlink")
        self._validate_root_metadata(info)

    @staticmethod
    def _validate_root_metadata(info: os.stat_result) -> None:
        if not stat.S_ISDIR(info.st_mode):
            raise LocalOwnerPathError("state root is not a directory")
        if info.st_uid != os.getuid():
            raise LocalOwnerPathError("state root is not owned by the current user")
        if info.st_mode & 0o022:
            raise LocalOwnerPathError("state root is writable by group or other users")

    @staticmethod
    def _validate_lock_metadata(info: os.stat_result) -> None:
        if not stat.S_ISREG(info.st_mode):
            raise LocalOwnerPathError("owner lock is not a regular file")
        if info.st_uid != os.getuid():
            raise LocalOwnerPathError("owner lock is not owned by the current user")

    def _assert_root_path(self) -> None:
        if self._root_fd is None or self._root_identity is None:
            raise LocalOwnerPathError("state root lease is unavailable")
        try:
            held = os.fstat(self._root_fd)
            named = os.stat(self._state_root, follow_symlinks=False)
        except OSError as error:
            self._raise_path_or_io(error, "state root identity cannot be checked")
        self._validate_root_metadata(held)
        self._validate_root_metadata(named)
        identity = (held.st_dev, held.st_ino)
        if identity != self._root_identity or (named.st_dev, named.st_ino) != identity:
            raise LocalOwnerPathError("state root identity changed")

    def _assert_paths(self) -> None:
        self._assert_root_path()
        if self._root_fd is None or self._lock_fd is None or self._lock_identity is None:
            raise LocalOwnerPathError("owner lock lease is unavailable")
        try:
            held = os.fstat(self._lock_fd)
            named = os.stat(_OWNER_LOCK_NAME, dir_fd=self._root_fd, follow_symlinks=False)
        except OSError as error:
            self._raise_path_or_io(error, "owner lock identity cannot be checked")
        self._validate_lock_metadata(held)
        self._validate_lock_metadata(named)
        identity = (held.st_dev, held.st_ino)
        if identity != self._lock_identity or (named.st_dev, named.st_ino) != identity:
            raise LocalOwnerPathError("owner lock identity changed")

    @staticmethod
    def _raise_path_or_io(error: OSError, message: str) -> None:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EISDIR):
            raise LocalOwnerPathError(message) from error
        raise LocalOwnerUnavailable(message) from error


def read_current_process_identity() -> LocalProcessIdentity:
    """Read this Linux process identity from the host boot ID and /proc stat."""
    try:
        return _read_complete_identity(os.getpid(), _read_bounded_file)
    except (OSError, ValueError, TypeError) as error:
        raise LocalProcessObservationError("current process identity is unavailable") from error


def read_current_boot_id() -> str:
    """Read the canonical host boot ID."""
    try:
        return _parse_boot_id(_read_bounded_file(_BOOT_ID_PATH, _MAX_BOOT_ID_BYTES))
    except (OSError, ValueError, TypeError) as error:
        raise LocalProcessObservationError("host boot identity is unavailable") from error


def observe_process(identity: LocalProcessIdentity) -> ProcessObservation:
    """Take one bounded observation of the exact requested Linux process identity."""
    valid = LocalProcessIdentity.model_validate(
        identity.model_dump() if isinstance(identity, LocalProcessIdentity) else identity
    )
    return _observe_process(valid, datetime.now(UTC), _read_bounded_file)


def _read_bounded_file(path: Path, limit: int) -> bytes:
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError:
        raise
    try:
        data = os.read(fd, limit)
        if len(data) >= limit:
            raise ValueError("bounded process file reached its maximum read size")
        return data
    finally:
        os.close(fd)


def _read_complete_identity(pid: int, reader: Callable[[Path, int], bytes]) -> LocalProcessIdentity:
    boot_bytes = reader(_BOOT_ID_PATH, _MAX_BOOT_ID_BYTES)
    boot_id = _parse_boot_id(boot_bytes)
    stat_bytes = reader(_PROC_ROOT / str(pid) / "stat", _MAX_STAT_BYTES)
    stat_pid, process_state, start_ticks = _parse_proc_stat(stat_bytes)
    if stat_pid != pid:
        raise ValueError("process stat PID does not match the requested PID")
    identity = LocalProcessIdentity(boot_id=boot_id, pid=pid, start_time_ticks=start_ticks)
    return identity


def _observe_process(
    requested: LocalProcessIdentity,
    observed_at: datetime,
    reader: Callable[[Path, int], bytes],
) -> ProcessObservation:
    boot_id: str | None = None
    boot_error: str | None = None
    try:
        boot_id = _parse_boot_id(reader(_BOOT_ID_PATH, _MAX_BOOT_ID_BYTES))
    except (OSError, ValueError, TypeError):
        boot_error = "host boot identity is unavailable or malformed"
    try:
        stat_bytes = reader(_PROC_ROOT / str(requested.pid) / "stat", _MAX_STAT_BYTES)
    except FileNotFoundError:
        if boot_id is None:
            return ProcessObservation(
                requested_identity=requested,
                observed_at=observed_at,
                status="UNKNOWN",
                diagnostic=boot_error or "host boot identity is unavailable",
            )
        return ProcessObservation(
            requested_identity=requested, observed_at=observed_at, status="ABSENT"
        )
    except OSError as error:
        diagnostic = (
            "process stat is unreadable"
            if error.errno in (errno.EACCES, errno.EPERM)
            else "process stat is unavailable"
        )
        return ProcessObservation(
            requested_identity=requested,
            observed_at=observed_at,
            status="UNKNOWN",
            diagnostic=diagnostic,
        )
    except (ValueError, TypeError):
        return ProcessObservation(
            requested_identity=requested,
            observed_at=observed_at,
            status="UNKNOWN",
            diagnostic="process stat is malformed or exceeds its read bound",
        )
    try:
        stat_pid, process_state, start_ticks = _parse_proc_stat(stat_bytes)
    except (ValueError, TypeError):
        return ProcessObservation(
            requested_identity=requested,
            observed_at=observed_at,
            status="UNKNOWN",
            diagnostic="process stat is malformed or exceeds its read bound",
        )
    if stat_pid != requested.pid:
        return ProcessObservation(
            requested_identity=requested,
            observed_at=observed_at,
            status="UNKNOWN",
            process_state=process_state,
            diagnostic="process stat PID does not match the requested PID",
        )
    if boot_id is None:
        return ProcessObservation(
            requested_identity=requested,
            observed_at=observed_at,
            status="UNKNOWN",
            process_state=process_state,
            diagnostic=boot_error or "host boot identity is unavailable",
        )
    observed = LocalProcessIdentity(
        boot_id=boot_id,
        pid=stat_pid,
        start_time_ticks=start_ticks,
    )
    status: Literal["MATCH", "DIFFERENT_IDENTITY"] = (
        "MATCH" if observed == requested else "DIFFERENT_IDENTITY"
    )
    return ProcessObservation(
        requested_identity=requested,
        observed_at=observed_at,
        status=status,
        observed_identity=observed,
        process_state=process_state,
    )


def _parse_boot_id(raw: bytes) -> str:
    if not isinstance(raw, bytes) or not 1 <= len(raw) < _MAX_BOOT_ID_BYTES:
        raise ValueError("boot ID is empty or exceeds its read bound")
    text = raw.decode("ascii").removesuffix("\n")
    parsed = uuid.UUID(text)
    if str(parsed) != text:
        raise ValueError("boot ID is not canonical")
    return text


def _parse_proc_stat(raw: bytes) -> tuple[int, str, int]:
    if not isinstance(raw, bytes) or not 1 <= len(raw) < _MAX_STAT_BYTES:
        raise ValueError("process stat is empty or exceeds its read bound")
    opening = raw.find(b"(")
    closing = raw.rfind(b")")
    if opening <= 0 or closing <= opening:
        raise ValueError("process stat command delimiters are malformed")
    prefix = raw[:opening]
    if not re.fullmatch(rb"[0-9]+\s+", prefix):
        raise ValueError("process stat PID is malformed")
    pid = int(prefix.strip())
    fields = raw[closing + 1 :].split()
    if len(fields) < 20 or len(fields[0]) != 1:
        raise ValueError("process stat fields are incomplete")
    try:
        process_state = fields[0].decode("ascii")
        start_raw = fields[19]
        if not re.fullmatch(rb"[0-9]+", start_raw):
            raise ValueError("process start time is malformed")
        start_ticks = int(start_raw)
    except UnicodeDecodeError as error:
        raise ValueError("process state is malformed") from error
    if not 1 <= pid <= 2**31 - 1 or process_state not in _PROCESS_STATES or start_ticks > 2**63 - 1:
        raise ValueError("process state or start time is outside its supported range")
    return pid, process_state, start_ticks


__all__ = [
    "LocalOwnerError",
    "LocalOwnerLock",
    "LocalOwnerLockContended",
    "LocalOwnerPathError",
    "LocalOwnerUnavailable",
    "LocalProcessObservationError",
    "ProcessObservation",
    "observe_process",
    "read_current_boot_id",
    "read_current_process_identity",
]
