"""Read-only pinned observations of the local systemd user-manager process."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import fcntl
import hashlib
import os
import re
import select
import stat
import struct
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Literal, Protocol, cast

from pydantic import Field, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel
from agent_harness.providers.codex.cgroup_v2 import (
    MAX_MOUNTINFO_BYTES,
    CgroupV2ObservationError,
    _parse_mountinfo,
)
from agent_harness.providers.codex.process_use import (
    INITIAL_CGROUP_NAMESPACE_INODE,
    MAX_MOUNT_VIEW_ATTEMPTS,
    NSFS_MAGIC,
    CodexProcessUseIntentV2,
    NamespaceDeviceInode,
    _CanonicalCgroupPathText,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    MAX_EXECUTABLE_BYTES,
    PhysicalIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
    attest_manager_root_identity,
    boot_ids_differ,
    canonical_capsule_bytes,
    capsule_sha256,
    decode_capsule,
    physical_identity_matches,
    verify_capsule_physical_identities,
)
from agent_harness.state.invocations import ProviderProcessUseIntent

MAX_SYSTEMCTL_OUTPUT_BYTES = 64 * 1024
MAX_PROC_FILE_BYTES = 64 * 1024

_DECIMAL = re.compile(r"^(?:0|[1-9][0-9]*)$")
_POSITIVE_DECIMAL = re.compile(r"^[1-9][0-9]*$")
_VALID_PROCESS_STATES = frozenset("RSDTtWKPI")
_NAMESPACE_NAMES = ("cgroup", "mnt")
_DELETED_MARKER = " (deleted)"
_RETAINED_AUDIT_FIELDS = frozenset(
    {"observed_at", "mount_id_set_sha256", "mount_count", "mountinfo_attempts"}
)
_MFD_CLOEXEC = 0x0001
_MFD_ALLOW_SEALING = 0x0002
_F_ADD_SEALS = 1033
_F_GET_SEALS = 1034
_SYSTEMCTL_SNAPSHOT_SEALS = 0x0001 | 0x0002 | 0x0004 | 0x0008


class ManagerContextUnavailableError(RuntimeError):
    """A stable, pinned local user-manager observation could not be established."""


class ExactUnitStopUncertainError(ManagerContextUnavailableError):
    """A dispatched exact-unit stop may have run, but its child was joined."""


type AttestationReason = Literal[
    "HARNESS_CGROUPNS_NOT_INITIAL",
    "MANAGER_QUERY_FAILED",
    "MANAGER_ROOT_MISMATCH",
    "MANAGER_ROOT_IDENTITY_CHANGED",
    "PROC_CGROUP_MALFORMED",
    "PROC_CGROUP_MISMATCH",
    "MANAGER_PROCESS_UNSTABLE",
    "MOUNTINFO_MALFORMED",
    "CGROUP2_MOUNT_INVALID",
    "MOUNT_VIEW_MISMATCH",
    "MOUNT_VIEW_UNSTABLE",
    "NAMESPACE_CHANGED",
]


class ManagerAttestationError(ManagerContextUnavailableError):
    """An unprivileged manager-root attestation check refused with a closed reason code."""

    def __init__(self, reason: AttestationReason, message: str) -> None:
        super().__init__(message)
        self.reason: AttestationReason = reason


class _QueryRunner(Protocol):
    def __call__(
        self,
        argv: tuple[str, ...],
        env: Mapping[str, str],
        timeout: float,
        *,
        pass_fds: tuple[int, ...],
    ) -> Awaitable[bytes]: ...


class _ProcReader(Protocol):
    def __call__(self, path: str, max_bytes: int) -> bytes: ...


class _NamespaceOpener(Protocol):
    """Opens one of the Harness's own namespace links; manager links are never opened."""

    def __call__(self, name: str) -> int: ...


@dataclass(frozen=True)
class _NamespaceFacts:
    filesystem_magic: int
    device: int
    inode: int


class _NamespaceProbe(Protocol):
    def __call__(self, fd: int) -> _NamespaceFacts: ...


class _PidfdOpener(Protocol):
    def __call__(self, pid: int) -> int: ...


class ManagerAnchorSnapshot(ContractModel):
    """One validated set of attested local manager and process facts, without boundary authority.

    Attestation version 1 carries no manager namespace descriptor identity: the manager's cgroup
    paths and mount view are attested from data an unprivileged process can read.
    """

    attestation_version: Literal[1] = 1
    manager_control_group: _CanonicalCgroupPathText
    user_service_control_group: _CanonicalCgroupPathText
    user_manager_init_scope_control_group: _CanonicalCgroupPathText
    user_service_unit_name: str
    user_service_main_pid: int = Field(strict=True, ge=1, le=2**31 - 1)
    main_pid_start_time: int = Field(strict=True, ge=1, le=2**63 - 1)
    proc_main_pid_cgroup: _CanonicalCgroupPathText
    observer_cgroup_namespace: NamespaceDeviceInode
    observer_mount_namespace: NamespaceDeviceInode
    manager_control_group_root_identity: PhysicalIdentity
    cgroup2_mount_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    cgroup2_mount_point: _CanonicalCgroupPathText
    mount_id_set_sha256: str = Field(
        strict=True, min_length=64, max_length=64, pattern="^[0-9a-f]{64}$"
    )
    mount_count: int = Field(strict=True, ge=1, le=2**31 - 1)
    mountinfo_attempts: int = Field(strict=True, ge=1, le=MAX_MOUNT_VIEW_ATTEMPTS)
    observed_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_attested_equations(self) -> ManagerAnchorSnapshot:
        if (
            self.manager_control_group != self.user_service_control_group
            or self.user_manager_init_scope_control_group
            != f"{self.manager_control_group}/init.scope"
            or self.proc_main_pid_cgroup != self.user_manager_init_scope_control_group
        ):
            raise ValueError("attested manager ControlGroup equation is inconsistent")
        if self.observer_cgroup_namespace.inode != INITIAL_CGROUP_NAMESPACE_INODE:
            raise ValueError("Harness cgroup namespace is not the initial cgroup namespace")
        return self

    def retained_identity(self) -> dict[str, Any]:
        """The stable attested facts compared across captures, without timestamps or audit data."""
        return self.model_dump(exclude=set(_RETAINED_AUDIT_FIELDS))


def same_retained_manager_identity(left: object, right: object) -> bool:
    """The one shared comparison of retained manager-anchor identity.

    Both operands must be exactly a `ManagerAnchorSnapshot`. The comparison ignores the capture
    timestamp and the audit-only mount-set digest, count and attempts, and compares every other
    attested fact, including the cgroup2 mount ID and the Harness namespace identities.
    """
    return (
        type(left) is ManagerAnchorSnapshot
        and type(right) is ManagerAnchorSnapshot
        and left.retained_identity() == right.retained_identity()
    )


@dataclass(frozen=True)
class PrelaunchManagerRoot:
    """Capsule-bound manager locator and held anchor captured before a process-use intent."""

    control_group: str
    physical_identity: PhysicalIdentity
    anchor: PinnedManagerAnchor


@dataclass
class PinnedManagerAnchor:
    """A context-bound anchor whose descriptors remain held until final revalidation."""

    before: ManagerAnchorSnapshot
    _capsule_digest: str
    _revalidator: Callable[[], Awaitable[ManagerAnchorSnapshot]]
    _held_fds: tuple[int, ...]
    _stop_capability: _ExactUnitStopCapability | None = None
    _stop_callback: Callable[[str], Awaitable[None]] | None = None
    _stop_unit_name: str | None = None
    _release_callback: Callable[[], None] | None = None
    _manager_root_stored_boot_id: str | None = None
    _manager_root_current_boot_id: str | None = None
    after: ManagerAnchorSnapshot | None = None
    _closed: bool = False
    _close_ready: bool = False

    @property
    def capsule_digest(self) -> str:
        """Digest of the immutable capsule whose Runtime descriptors this anchor holds."""
        return self._capsule_digest

    async def revalidate(self) -> ManagerAnchorSnapshot:
        if self._closed:
            raise ManagerContextUnavailableError("pinned manager context is already closed")
        snapshot = await self._revalidator()
        if not same_retained_manager_identity(snapshot, self.before):
            raise ManagerContextUnavailableError("manager or process identity changed")
        self.after = snapshot
        self._close_ready = True
        return snapshot

    def close_after_revalidation(self) -> None:
        """Close retained manager descriptors only after a successful final revalidation."""
        if self._closed or not self._close_ready:
            raise ManagerContextUnavailableError(
                "manager descriptors require a successful final revalidation before close"
            )
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        release = self._release_callback
        self._release_callback = None
        if release is not None:
            release()

    def _require_stop_unit(self, expected_unit_name: str) -> _ExactUnitStopCapability:
        capability = self._stop_capability
        if capability is None or capability.unit_name != expected_unit_name:
            raise ManagerContextUnavailableError("manager anchor is bound to another exact unit")
        return capability

    def _validate_stop_unit(self, expected_unit_name: str) -> None:
        if self._stop_callback is not None:
            if expected_unit_name != self._stop_unit_name:
                raise ManagerContextUnavailableError(
                    "manager anchor is bound to another exact unit"
                )
            return
        self._require_stop_unit(expected_unit_name)

    async def _stop_exact_unit(self, expected_unit_name: str) -> None:
        """Run the one fixed exact-unit stop operation through this anchor's sealed snapshot."""
        if self._closed:
            raise ManagerContextUnavailableError("pinned manager context is already closed")
        if self._stop_callback is not None:
            self._validate_stop_unit(expected_unit_name)
            await self._stop_callback(expected_unit_name)
            return
        capability = self._require_stop_unit(expected_unit_name)
        unit_name = capability.unit_name
        if (
            not isinstance(unit_name, str)
            or not unit_name.endswith(".scope")
            or not unit_name.isascii()
            or any(character.isspace() or character == "\x00" for character in unit_name)
        ):
            raise ManagerContextUnavailableError("exact unit name is malformed")
        argv = (
            f"/proc/self/fd/{capability.systemctl_fd}",
            "--user",
            "--no-pager",
            "--no-ask-password",
            "stop",
            unit_name,
        )
        await _run_systemctl_stop(
            argv,
            capability.environment,
            capability.timeout,
            pass_fds=(capability.systemctl_fd,),
        )

    @property
    def held_descriptor_count(self) -> int:
        """The number of descriptors held for this context, exposed for diagnostics/tests."""
        return len(self._held_fds)


@dataclass(frozen=True)
class _ExactUnitStopCapability:
    """Immutable binding between one anchor, one exact unit and its pinned command context."""

    unit_name: str
    systemctl_fd: int
    environment: Mapping[str, str]
    timeout: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "environment", MappingProxyType(dict(self.environment)))


@dataclass(frozen=True)
class _ProcessFacts:
    """Identity facts of the pinned manager process.

    The scheduler state is validated as live on every read but is not part of the identity: a
    busy manager legitimately moves between S, R and D between two reads.
    """

    pid: int
    state: str = field(compare=False)
    start_time: int
    cgroup: str


@dataclass(frozen=True)
class _ServiceProperties:
    unit_id: str
    load_state: str
    active_state: str
    control_group: str
    main_pid: int


@dataclass(frozen=True)
class _ManagerQueries:
    user_root: str
    init_scope: str
    service: _ServiceProperties


@dataclass(frozen=True)
class _MountView:
    mount_id_set_sha256: str
    mount_count: int
    cgroup2_mount_id: int
    cgroup2_mount_point: str
    attempts: int


@dataclass(frozen=True)
class _OpenedDirectory:
    fd: int
    path: str
    parent_fd: int | None
    name: str | None
    identity: PhysicalIdentity


def _create_sealed_snapshot_fd() -> int:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        memfd_create = libc.memfd_create
    except (AttributeError, OSError) as error:
        raise _unavailable("immutable pinned systemctl snapshots are unavailable", error)
    memfd_create.argtypes = (ctypes.c_char_p, ctypes.c_uint)
    memfd_create.restype = ctypes.c_int
    fd = cast(
        int,
        memfd_create(
            b"agent-harness-systemctl",
            _MFD_CLOEXEC | _MFD_ALLOW_SEALING,
        ),
    )
    if fd < 0:
        error_number = ctypes.get_errno()
        raise _unavailable(
            "immutable pinned systemctl snapshots are unavailable",
            OSError(error_number, os.strerror(error_number)),
        )
    return fd


def _unavailable(
    message: str, error: BaseException | None = None
) -> ManagerContextUnavailableError:
    result = ManagerContextUnavailableError(message)
    if error is not None:
        result.__cause__ = error
    return result


def _refuse(
    reason: AttestationReason, message: str, error: BaseException | None = None
) -> ManagerAttestationError:
    result = ManagerAttestationError(reason, message)
    if error is not None:
        result.__cause__ = error
    return result


def _as_attestation_error(
    error: ManagerContextUnavailableError, reason: AttestationReason
) -> ManagerAttestationError:
    """Keep an already classified refusal; otherwise classify an existing base-class refusal."""
    if isinstance(error, ManagerAttestationError):
        return error
    return _refuse(reason, str(error), error)


def _canonical_cgroup_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.is_absolute()
        or value == "/"
        or value.startswith("//")
        or str(path) != value
        or ".." in path.parts
        or "\x00" in value
    ):
        raise _unavailable("systemd returned a noncanonical ControlGroup path")
    try:
        value.encode("ascii")
    except UnicodeEncodeError as error:
        raise _unavailable("ControlGroup path is not ASCII", error)
    return value


def _read_proc_file(path: str, max_bytes: int) -> bytes:
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise _unavailable("cannot open the exact manager proc file", error)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise _unavailable("manager proc path is not a regular file")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(4096, max_bytes + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise _unavailable("manager proc file exceeds the supported size")
            chunks.append(chunk)
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_mode) != (
            after.st_dev,
            after.st_ino,
            after.st_mode,
        ):
            raise _unavailable("manager proc file changed during observation")
        return b"".join(chunks)
    except OSError as error:
        raise _unavailable("cannot read the exact manager proc file", error)
    finally:
        os.close(fd)


def _parse_proc_stat(payload: bytes, expected_pid: int) -> tuple[str, int]:
    if len(payload) > MAX_PROC_FILE_BYTES:
        raise _unavailable("manager proc stat exceeds the supported size")
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError as error:
        raise _unavailable("manager proc stat is not ASCII", error)
    left = text.find("(")
    right = text.rfind(")")
    if (
        left <= 0
        or right <= left
        or "\x00" in text
        or "\r" in text
        or not text.endswith("\n")
        or "\n" in text[:-1]
        or not text[:left].endswith(" ")
    ):
        raise _unavailable("manager proc stat is malformed")
    pid_text = text[: left - 1]
    if not _POSITIVE_DECIMAL.fullmatch(pid_text) or int(pid_text) != expected_pid:
        raise _unavailable("manager proc stat PID does not match MainPID")
    fields = text[right + 1 :].split()
    if len(fields) < 20:
        raise _unavailable("manager proc stat has too few fields")
    state = fields[0]
    start_text = fields[19]
    if state not in _VALID_PROCESS_STATES:
        raise _unavailable("manager process is not in a supported live state")
    if not _POSITIVE_DECIMAL.fullmatch(start_text):
        raise _unavailable("manager proc start time is malformed")
    start_time = int(start_text)
    if start_time > 2**63 - 1:
        raise _unavailable("manager proc start time exceeds the supported range")
    return state, start_time


def _parse_proc_cgroup(payload: bytes, manager_root: str) -> str:
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError as error:
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup is not ASCII", error)
    if not text or not text.endswith("\n") or "\x00" in text or "\r" in text:
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup is malformed")
    lines = text[:-1].split("\n")
    if len(lines) != 1:
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup must contain one unified entry")
    fields = lines[0].split(":", 2)
    if len(fields) != 3 or fields[0] != "0" or fields[1] != "":
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup is not a unified hierarchy")
    if fields[2].endswith(_DELETED_MARKER):
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup path is marked deleted")
    try:
        cgroup = _canonical_cgroup_path(fields[2])
    except ManagerContextUnavailableError as error:
        raise _refuse("PROC_CGROUP_MALFORMED", "manager proc cgroup path is noncanonical", error)
    expected = f"{manager_root.rstrip('/')}/init.scope"
    if cgroup != expected:
        raise _refuse(
            "PROC_CGROUP_MISMATCH", "manager process is not in the exact init.scope cgroup"
        )
    return cgroup


def _identity(path: str, info: os.stat_result) -> PhysicalIdentity:
    if not stat.S_ISDIR(info.st_mode):
        raise _unavailable("manager ControlGroup path is not a directory")
    return PhysicalIdentity(
        path=path,
        kind="directory",
        device=info.st_dev,
        inode=info.st_ino,
        owner_uid=info.st_uid,
        mode=stat.S_IMODE(info.st_mode),
    )


def _open_directory_chain(path: str, stack: ExitStack) -> tuple[list[_OpenedDirectory], int]:
    parsed = PurePosixPath(path)
    if not parsed.is_absolute() or str(parsed) != path or ".." in parsed.parts:
        raise _unavailable("manager ControlGroup physical path is not canonical")
    try:
        path.encode("ascii")
    except UnicodeEncodeError as error:
        raise _unavailable("manager ControlGroup physical path is not ASCII", error)
    if not all(hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC")):
        raise _unavailable("safe manager directory traversal is unsupported")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        root_fd = os.open("/", flags)
    except OSError as error:
        raise _unavailable("cannot open the filesystem root safely", error)
    stack.callback(os.close, root_fd)
    opened = [_OpenedDirectory(root_fd, "/", None, None, _identity("/", os.fstat(root_fd)))]
    current_fd = root_fd
    current_path = ""
    for name in parsed.parts[1:]:
        current_path = f"{current_path}/{name}"
        try:
            fd = os.open(name, flags, dir_fd=current_fd)
        except OSError as error:
            raise _unavailable("cannot open a manager ControlGroup component safely", error)
        stack.callback(os.close, fd)
        directory = _OpenedDirectory(
            fd=fd,
            path=current_path,
            parent_fd=current_fd,
            name=name,
            identity=_identity(current_path, os.fstat(fd)),
        )
        opened.append(directory)
        current_fd = fd
    return opened, current_fd


def _verify_directory_chain(opened: Sequence[_OpenedDirectory]) -> None:
    for directory in opened:
        try:
            descriptor_identity = _identity(directory.path, os.fstat(directory.fd))
            if descriptor_identity != directory.identity:
                raise _unavailable("manager ControlGroup descriptor identity changed")
            if directory.parent_fd is not None and directory.name is not None:
                named = os.stat(directory.name, dir_fd=directory.parent_fd, follow_symlinks=False)
                if _identity(directory.path, named) != directory.identity:
                    raise _unavailable("manager ControlGroup path was replaced")
        except OSError as error:
            raise _unavailable("cannot recheck the manager ControlGroup path", error)


def _open_namespace_fd(name: str) -> int:
    """Open one of the Harness's own namespace links; manager namespace links are never opened."""
    if name not in _NAMESPACE_NAMES:
        raise _unavailable("unsupported namespace name")
    path = f"/proc/self/ns/{name}"
    try:
        return os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except OSError as error:
        if name == "cgroup":
            raise _refuse(
                "HARNESS_CGROUPNS_NOT_INITIAL", "cannot open the Harness cgroup namespace", error
            )
        raise _unavailable("cannot open a required Harness namespace", error)


def _probe_namespace_fd(fd: int) -> _NamespaceFacts:
    try:
        info = os.fstat(fd)
        libc = ctypes.CDLL(None, use_errno=True)
        fstatfs = libc.fstatfs
        fstatfs.argtypes = (ctypes.c_int, ctypes.c_void_p)
        fstatfs.restype = ctypes.c_int
        buffer = ctypes.create_string_buffer(256)
        if fstatfs(fd, ctypes.addressof(buffer)) != 0:
            error_number = ctypes.get_errno()
            raise OSError(error_number, os.strerror(error_number))
    except (AttributeError, OSError) as error:
        raise _unavailable("cannot inspect a held namespace descriptor", error)
    (magic,) = struct.unpack_from("@l", buffer.raw)
    return _NamespaceFacts(magic & 0xFFFFFFFF, info.st_dev, info.st_ino)


def _namespace_identity(facts: _NamespaceFacts) -> NamespaceDeviceInode:
    if facts.inode <= 0:
        raise _unavailable("namespace descriptor has an invalid inode")
    return NamespaceDeviceInode(device=facts.device, inode=facts.inode)


def _require_initial_cgroup_namespace(facts: _NamespaceFacts) -> None:
    if facts.filesystem_magic != NSFS_MAGIC or facts.inode != INITIAL_CGROUP_NAMESPACE_INODE:
        raise _refuse(
            "HARNESS_CGROUPNS_NOT_INITIAL",
            "the Harness is not in the initial cgroup namespace",
        )


def _open_harness_namespaces(
    stack: ExitStack,
    opener: _NamespaceOpener,
    probe: _NamespaceProbe,
) -> dict[str, int]:
    """Step 1: require the initial cgroup namespace and hold both Harness namespace links."""
    opened: dict[str, int] = {}
    for namespace in _NAMESPACE_NAMES:
        fd = opener(namespace)
        stack.callback(os.close, fd)
        opened[namespace] = fd
        facts = probe(fd)
        if namespace == "cgroup":
            _require_initial_cgroup_namespace(facts)
    return opened


def _reopen_and_check_harness_namespaces(
    held: Mapping[str, int],
    opener: _NamespaceOpener,
    probe: _NamespaceProbe,
) -> dict[str, NamespaceDeviceInode]:
    current: dict[str, NamespaceDeviceInode] = {}
    with ExitStack() as stack:
        for namespace in _NAMESPACE_NAMES:
            fd = opener(namespace)
            stack.callback(os.close, fd)
            facts = probe(fd)
            if namespace == "cgroup":
                _require_initial_cgroup_namespace(facts)
            identity = _namespace_identity(facts)
            if identity != _namespace_identity(probe(held[namespace])):
                raise _refuse("NAMESPACE_CHANGED", "Harness namespace changed during observation")
            current[namespace] = identity
    return current


def _open_pidfd(pid: int) -> int:
    if type(pid) is not int or not 1 <= pid <= 2**31 - 1:
        raise _unavailable("user-manager MainPID is outside the supported range")
    try:
        opener = getattr(os, "pidfd_open", None)
        if callable(opener):
            return cast(int, opener(pid, 0))

        libc_opener = getattr(ctypes.CDLL(None, use_errno=True), "pidfd_open", None)
        if not callable(libc_opener):
            raise _unavailable("pidfd is unavailable in Python and the C runtime")
        libc_opener.argtypes = [ctypes.c_int, ctypes.c_uint]
        libc_opener.restype = ctypes.c_int
        fd = cast(int, libc_opener(pid, 0))
        if fd < 0:
            error_number = ctypes.get_errno()
            raise OSError(error_number, os.strerror(error_number))
        return fd
    except (OSError, OverflowError, ValueError) as error:
        raise _unavailable("cannot pin the user-manager MainPID", error)


def _open_pinned_systemctl(capsule: RecoveryCapsule, stack: ExitStack) -> int:
    executable = next(item.identity for item in capsule.executables if item.name == "systemctl")
    expected = executable.physical
    if not all(hasattr(os, flag) for flag in ("O_NOFOLLOW", "O_CLOEXEC")):
        raise _unavailable("safe pinned systemctl opening is unsupported")
    try:
        fd = os.open(
            expected.path,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0),
        )
    except OSError as error:
        raise _unavailable("cannot open the pinned systemctl executable", error)
    stack.callback(os.close, fd)
    snapshot_fd = _create_sealed_snapshot_fd()
    stack.callback(os.close, snapshot_fd)
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_EXECUTABLE_BYTES:
        raise _unavailable("pinned systemctl executable is not a bounded regular file")
    before_snapshot = (
        before.st_dev,
        before.st_ino,
        before.st_uid,
        stat.S_IMODE(before.st_mode),
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    )
    if before_snapshot[:4] != (
        expected.device,
        expected.inode,
        expected.owner_uid,
        expected.mode,
    ):
        raise _unavailable("pinned systemctl physical identity changed")
    digest = hashlib.sha256()
    total = 0
    try:
        while True:
            chunk = os.read(fd, min(1024 * 1024, MAX_EXECUTABLE_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_EXECUTABLE_BYTES:
                raise _unavailable("pinned systemctl executable exceeds the supported size")
            digest.update(chunk)
            offset = 0
            while offset < len(chunk):
                written = os.write(snapshot_fd, chunk[offset:])
                if written <= 0:
                    raise _unavailable("cannot write the pinned systemctl snapshot")
                offset += written
        after = os.fstat(fd)
        after_snapshot = (
            after.st_dev,
            after.st_ino,
            after.st_uid,
            stat.S_IMODE(after.st_mode),
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        )
        if after_snapshot != before_snapshot or digest.hexdigest() != executable.sha256:
            raise _unavailable("pinned systemctl content or identity changed")
        if total != before.st_size:
            raise _unavailable("pinned systemctl size changed while it was copied")
        named = os.stat(expected.path, follow_symlinks=False)
        if (
            not stat.S_ISREG(named.st_mode)
            or (
                named.st_dev,
                named.st_ino,
                named.st_uid,
                stat.S_IMODE(named.st_mode),
            )
            != before_snapshot[:4]
        ):
            raise _unavailable("systemctl path was replaced after it was opened")
        os.fchmod(snapshot_fd, stat.S_IMODE(before.st_mode))
        fcntl.fcntl(snapshot_fd, _F_ADD_SEALS, _SYSTEMCTL_SNAPSHOT_SEALS)
        if fcntl.fcntl(snapshot_fd, _F_GET_SEALS) & _SYSTEMCTL_SNAPSHOT_SEALS != (
            _SYSTEMCTL_SNAPSHOT_SEALS
        ):
            raise _unavailable("pinned systemctl snapshot could not be sealed")
        snapshot_info = os.fstat(snapshot_fd)
        if (
            not stat.S_ISREG(snapshot_info.st_mode)
            or snapshot_info.st_size != total
            or stat.S_IMODE(snapshot_info.st_mode) != stat.S_IMODE(before.st_mode)
        ):
            raise _unavailable("pinned systemctl snapshot identity is invalid")
        snapshot_digest = hashlib.sha256()
        snapshot_total = 0
        while True:
            chunk = os.pread(
                snapshot_fd,
                min(1024 * 1024, MAX_EXECUTABLE_BYTES + 1 - snapshot_total),
                snapshot_total,
            )
            if not chunk:
                break
            snapshot_total += len(chunk)
            if snapshot_total > MAX_EXECUTABLE_BYTES:
                raise _unavailable("pinned systemctl snapshot exceeds the supported size")
            snapshot_digest.update(chunk)
        if snapshot_total != total or snapshot_digest.hexdigest() != executable.sha256:
            raise _unavailable("pinned systemctl snapshot content does not match the capsule")
    except OSError as error:
        raise _unavailable("cannot verify the pinned systemctl executable", error)
    return snapshot_fd


def _ensure_pidfd_live(fd: int) -> None:
    poller = select.poll()
    try:
        poller.register(fd, select.POLLIN | select.POLLHUP | select.POLLERR)
        events = poller.poll(0)
    except OSError as error:
        raise _unavailable("cannot inspect the pinned MainPID", error)
    if events:
        raise _refuse("MANAGER_PROCESS_UNSTABLE", "pinned user-manager MainPID has exited")


def _parse_property_output(payload: bytes, expected: frozenset[str]) -> dict[str, str]:
    if len(payload) > MAX_SYSTEMCTL_OUTPUT_BYTES:
        raise _unavailable("systemctl property output exceeds the supported size")
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError as error:
        raise _unavailable("systemctl property output is not ASCII", error)
    if not text or not text.endswith("\n") or "\x00" in text or "\r" in text:
        raise _unavailable("systemctl property output is malformed")
    values: dict[str, str] = {}
    for line in text[:-1].split("\n"):
        key, separator, value = line.partition("=")
        if not separator or key not in expected or key in values or not value:
            raise _unavailable("systemctl property output has a missing or duplicate field")
        values[key] = value
    if values.keys() != expected:
        raise _unavailable("systemctl property output is incomplete")
    return values


def _parse_user_manager(payload: bytes) -> str:
    values = _parse_property_output(payload, frozenset({"ControlGroup"}))
    return _canonical_cgroup_path(values["ControlGroup"])


def _parse_user_service(payload: bytes, unit_name: str) -> _ServiceProperties:
    values = _parse_property_output(
        payload,
        frozenset({"Id", "LoadState", "ActiveState", "ControlGroup", "MainPID"}),
    )
    if (
        values["Id"] != unit_name
        or values["LoadState"] != "loaded"
        or values["ActiveState"] != "active"
    ):
        raise _unavailable("systemd returned an unexpected user service identity or state")
    main_pid_text = values["MainPID"]
    if not _POSITIVE_DECIMAL.fullmatch(main_pid_text):
        raise _unavailable("systemd returned an invalid user service MainPID")
    main_pid = int(main_pid_text)
    if main_pid > 2**31 - 1:
        raise _unavailable("systemd returned an out-of-range user service MainPID")
    return _ServiceProperties(
        unit_id=values["Id"],
        load_state=values["LoadState"],
        active_state=values["ActiveState"],
        control_group=_canonical_cgroup_path(values["ControlGroup"]),
        main_pid=main_pid,
    )


def _query_argv(
    systemctl_fd: int,
    *,
    user_manager: bool,
    service_unit: str,
    init_scope: bool = False,
) -> tuple[str, ...]:
    endpoint = "--user" if user_manager else "--system"
    properties = (
        ("ControlGroup",)
        if user_manager
        else (
            "Id",
            "LoadState",
            "ActiveState",
            "ControlGroup",
            "MainPID",
        )
    )
    command = (
        f"/proc/self/fd/{systemctl_fd}",
        endpoint,
        "show",
        "--all",
        "--no-pager",
        "--no-ask-password",
        *(f"--property={name}" for name in properties),
    )
    if user_manager:
        return (*command, "init.scope") if init_scope else command
    return (*command, service_unit)


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(min(4096, limit + 1 - total))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > limit:
            raise _unavailable("systemctl output exceeds the supported size")
        chunks.append(chunk)


async def _run_systemctl_query(
    argv: tuple[str, ...],
    env: Mapping[str, str],
    timeout: float,
    *,
    pass_fds: tuple[int, ...] = (),
) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=dict(env),
            limit=MAX_SYSTEMCTL_OUTPUT_BYTES + 1,
            pass_fds=pass_fds,
        )
    except (OSError, ValueError) as error:
        raise _unavailable("pinned systemctl query could not be started", error)
    if process.stdout is None or process.stderr is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise _unavailable("pinned systemctl query has no bounded output pipes")
    stdout_task = asyncio.create_task(_read_bounded(process.stdout, MAX_SYSTEMCTL_OUTPUT_BYTES))
    stderr_task = asyncio.create_task(_read_bounded(process.stderr, MAX_SYSTEMCTL_OUTPUT_BYTES))
    try:
        async with asyncio.timeout(timeout):
            stdout, _stderr = await asyncio.gather(stdout_task, stderr_task)
            returncode = await process.wait()
    except BaseException as error:
        for task in (stdout_task, stderr_task):
            if not task.done():
                task.cancel()
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
        with contextlib.suppress(BaseException):
            await asyncio.shield(process.wait())
        await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
        if isinstance(error, TimeoutError):
            raise _unavailable("pinned systemctl query timed out", error)
        if isinstance(error, asyncio.CancelledError):
            raise
        if isinstance(error, ManagerContextUnavailableError):
            raise error
        raise _unavailable("pinned systemctl query failed", error)
    if returncode != 0:
        raise _unavailable("pinned systemctl query returned an error")
    return stdout


async def _run_systemctl_stop(
    argv: tuple[str, ...],
    env: Mapping[str, str],
    timeout: float,
    *,
    pass_fds: tuple[int, ...],
) -> None:
    """Execute only the anchor-owned stop invocation with bounded output and cleanup."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=dict(env),
            limit=MAX_SYSTEMCTL_OUTPUT_BYTES + 1,
            pass_fds=pass_fds,
        )
    except (OSError, ValueError) as error:
        raise _unavailable("pinned systemctl stop could not be started", error)
    if process.stdout is None or process.stderr is None:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise ExactUnitStopUncertainError("pinned systemctl stop has no bounded output pipes")
    stdout_task = asyncio.create_task(_read_bounded(process.stdout, MAX_SYSTEMCTL_OUTPUT_BYTES))
    stderr_task = asyncio.create_task(_read_bounded(process.stderr, MAX_SYSTEMCTL_OUTPUT_BYTES))
    try:
        async with asyncio.timeout(timeout):
            await asyncio.gather(stdout_task, stderr_task)
            returncode = await process.wait()
    except BaseException as error:
        cleanup = asyncio.create_task(
            _cleanup_systemctl_stop_child(process, (stdout_task, stderr_task))
        )
        await _await_systemctl_stop_cleanup(cleanup)
        if isinstance(error, TimeoutError):
            raise ExactUnitStopUncertainError("pinned systemctl stop timed out") from error
        if isinstance(error, asyncio.CancelledError):
            raise
        raise ExactUnitStopUncertainError("pinned systemctl stop failed") from error
    if returncode != 0:
        raise ExactUnitStopUncertainError("pinned systemctl stop returned an error")


async def _discard_systemctl_output(reader: asyncio.StreamReader) -> None:
    while await reader.read(8192):
        pass


async def _cleanup_systemctl_stop_child(
    process: asyncio.subprocess.Process,
    output_tasks: tuple[asyncio.Task[bytes], asyncio.Task[bytes]],
) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    for reader_task in output_tasks:
        if not reader_task.done():
            reader_task.cancel()
    await asyncio.gather(*output_tasks, return_exceptions=True)
    assert process.stdout is not None and process.stderr is not None
    drains = (
        asyncio.create_task(_discard_systemctl_output(process.stdout)),
        asyncio.create_task(_discard_systemctl_output(process.stderr)),
    )
    await asyncio.gather(process.wait(), *drains)


async def _await_systemctl_stop_cleanup(cleanup: asyncio.Task[None]) -> None:
    cancelled = False
    while True:
        try:
            await asyncio.shield(cleanup)
            break
        except asyncio.CancelledError:
            if cleanup.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError


def _proc_path(proc_root: Path, pid: int | Literal["self"], filename: str) -> str:
    if filename not in {"stat", "cgroup", "mountinfo"}:
        raise _unavailable("unsupported manager proc filename")
    return str(proc_root / str(pid) / filename)


def _read_process_facts(
    pid: int,
    manager_root: str,
    proc_root: Path,
    proc_reader: _ProcReader,
) -> _ProcessFacts:
    try:
        stat_payload = proc_reader(_proc_path(proc_root, pid, "stat"), MAX_PROC_FILE_BYTES)
        state, start_time = _parse_proc_stat(stat_payload, pid)
        cgroup_payload = proc_reader(_proc_path(proc_root, pid, "cgroup"), MAX_PROC_FILE_BYTES)
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_PROCESS_UNSTABLE")
    cgroup = _parse_proc_cgroup(cgroup_payload, manager_root)
    return _ProcessFacts(pid, state, start_time, cgroup)


def _open_manager_root(
    capsule: RecoveryCapsule,
    manager_root: str,
    expected_identity: PhysicalIdentity,
    stack: ExitStack,
    *,
    stored_boot_id: str | None,
    current_boot_id: str | None,
) -> tuple[list[_OpenedDirectory], int, PhysicalIdentity]:
    root_path = capsule.cgroup_root.path
    expected_cgroup_path = expected_identity.path
    relative = manager_root.lstrip("/")
    expected_path = str(Path(root_path) / relative) if relative else root_path
    if expected_path != expected_cgroup_path:
        raise _unavailable("manager ControlGroup physical path disagrees with its intent")
    directories, root_fd = _open_directory_chain(root_path, stack)
    root_identity = _identity(root_path, os.fstat(root_fd))
    if root_identity != capsule.cgroup_root:
        raise _unavailable("capsule cgroup root physical identity changed")
    parent_fd = root_fd
    current_path = root_path.rstrip("/")
    for name in manager_root.strip("/").split("/"):
        if not name:
            continue
        current_path = f"{current_path}/{name}" if current_path else f"/{name}"
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except OSError as error:
            raise _unavailable("cannot open a manager ControlGroup component safely", error)
        stack.callback(os.close, fd)
        directory = _OpenedDirectory(
            fd=fd,
            path=current_path,
            parent_fd=parent_fd,
            name=name,
            identity=_identity(current_path, os.fstat(fd)),
        )
        directories.append(directory)
        parent_fd = fd
    manager_identity = _identity(expected_cgroup_path, os.fstat(parent_fd))
    accepted = attest_manager_root_identity(
        manager_identity,
        expected_identity,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )
    if accepted is None:
        raise _unavailable("manager ControlGroup root physical identity changed")
    return directories, parent_fd, accepted


def _open_verified_directory(
    expected: PhysicalIdentity,
    stack: ExitStack,
    *,
    device: bool = True,
) -> tuple[list[_OpenedDirectory], int]:
    if expected.kind != "directory" or expected.sha256 is not None:
        raise _unavailable("pinned path is not a directory identity")
    directories, directory_fd = _open_directory_chain(expected.path, stack)
    actual = _identity(expected.path, os.fstat(directory_fd))
    if not physical_identity_matches(actual, expected, device=device):
        raise _unavailable("pinned directory physical identity changed")
    _verify_directory_chain(directories)
    return directories, directory_fd


def _recheck_pidfd(fd: int) -> None:
    _ensure_pidfd_live(fd)


async def _query_manager_pair(
    capsule: RecoveryCapsule,
    systemctl_fd: int,
    service_unit: str,
    runtime_fd: int,
    runtime_directories: Sequence[_OpenedDirectory],
    runner: _QueryRunner,
) -> _ManagerQueries:
    """Step 2: read `M`, `I` and `S` through the pinned systemctl, bracketed by directory checks."""
    env = {
        "PATH": capsule.scope.launcher_path,
        "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
    }
    timeout = capsule.scope.command_timeout
    pass_fds = (systemctl_fd,)

    def checked_runtime_directory(label: str) -> None:
        _verify_directory_chain(runtime_directories)
        if not physical_identity_matches(
            _identity(capsule.runtime_dir.path, os.fstat(runtime_fd)),
            runtime_directories[-1].identity,
        ):
            raise _unavailable(f"capsule runtime directory path changed during {label}")

    _verify_directory_chain(runtime_directories)
    if not physical_identity_matches(
        _identity(capsule.runtime_dir.path, os.fstat(runtime_fd)),
        runtime_directories[-1].identity,
    ):
        raise _unavailable("capsule runtime directory descriptor identity changed")
    try:
        user_payload = await runner(
            _query_argv(systemctl_fd, user_manager=True, service_unit=service_unit),
            env,
            timeout,
            pass_fds=pass_fds,
        )
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_QUERY_FAILED")
    checked_runtime_directory("user query")
    try:
        init_payload = await runner(
            _query_argv(
                systemctl_fd, user_manager=True, service_unit=service_unit, init_scope=True
            ),
            env,
            timeout,
            pass_fds=pass_fds,
        )
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_QUERY_FAILED")
    checked_runtime_directory("init.scope query")
    try:
        service_payload = await runner(
            _query_argv(systemctl_fd, user_manager=False, service_unit=service_unit),
            env,
            timeout,
            pass_fds=pass_fds,
        )
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_QUERY_FAILED")
    checked_runtime_directory("service query")
    try:
        return _ManagerQueries(
            user_root=_parse_user_manager(user_payload),
            init_scope=_parse_user_manager(init_payload),
            service=_parse_user_service(service_payload, service_unit),
        )
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_QUERY_FAILED")


def _require_manager_path_equation(queries: _ManagerQueries, expected_root: str) -> None:
    """Step 3: `M`, `S` and the expected root are equal and `I` is that root plus `/init.scope`."""
    if (
        queries.user_root != expected_root
        or queries.service.control_group != expected_root
        or queries.init_scope != f"{expected_root}/init.scope"
    ):
        raise _refuse(
            "MANAGER_ROOT_MISMATCH",
            "user and system manager ControlGroup roots do not match intent",
        )


type _MountSnapshot = tuple[frozenset[int], tuple[int, int, int, int, str, str, str, str]]


def _read_mount_snapshot(
    label: int | Literal["self"],
    capsule: RecoveryCapsule,
    proc_root: Path,
    proc_reader: _ProcReader,
) -> _MountSnapshot:
    """Read and strictly parse one process's mountinfo into its comparable mount view."""
    payload = proc_reader(_proc_path(proc_root, label, "mountinfo"), MAX_MOUNTINFO_BYTES)
    try:
        entries = _parse_mountinfo(payload)
    except CgroupV2ObservationError as error:
        raise _refuse("MOUNTINFO_MALFORMED", "mountinfo is malformed or unsupported", error)
    cgroup_root = capsule.cgroup_root.path
    cgroup2 = [entry for entry in entries if entry.filesystem == "cgroup2"]
    if len(cgroup2) != 1:
        raise _refuse("CGROUP2_MOUNT_INVALID", "mountinfo must contain exactly one cgroup2 mount")
    entry = cgroup2[0]
    nested_prefix = cgroup_root.rstrip("/") + "/"
    if (
        entry.mount_point != cgroup_root
        or entry.root != "/"
        or any(other.mount_point.startswith(nested_prefix) for other in entries)
    ):
        raise _refuse(
            "CGROUP2_MOUNT_INVALID",
            "cgroup2 mount is not a full-root mount at the pinned root without nested mounts",
        )
    return (
        frozenset(item.mount_id for item in entries),
        (
            entry.mount_id,
            entry.parent_id,
            entry.major,
            entry.minor,
            entry.root,
            entry.mount_point,
            entry.filesystem,
            entry.source,
        ),
    )


def _attest_mount_view(
    pid: int,
    capsule: RecoveryCapsule,
    proc_root: Path,
    proc_reader: _ProcReader,
    pidfd: int,
) -> _MountView:
    """Step 6: manager and Harness mountinfo must agree in two consecutive read pairs.

    Up to `MAX_MOUNT_VIEW_ATTEMPTS` attempts are made; each passing attempt itself consists of two
    matching read pairs, so a retry never weakens the check.
    """
    cross_process_difference = False
    for attempt in range(1, MAX_MOUNT_VIEW_ATTEMPTS + 1):
        pairs: list[tuple[_MountSnapshot, _MountSnapshot]] = []
        for _ in range(2):
            try:
                manager = _read_mount_snapshot(pid, capsule, proc_root, proc_reader)
                harness = _read_mount_snapshot("self", capsule, proc_root, proc_reader)
            except ManagerAttestationError:
                raise
            except ManagerContextUnavailableError as error:
                _recheck_pidfd(pidfd)
                raise _refuse("MOUNTINFO_MALFORMED", "mountinfo cannot be read", error)
            pairs.append((manager, harness))
        cross_process_difference = any(manager != harness for manager, harness in pairs)
        if not cross_process_difference and pairs[0] == pairs[1]:
            ids, entry = pairs[0][0]
            digest = hashlib.sha256("".join(f"{item}\n" for item in sorted(ids)).encode("ascii"))
            return _MountView(
                mount_id_set_sha256=digest.hexdigest(),
                mount_count=len(ids),
                cgroup2_mount_id=entry[0],
                cgroup2_mount_point=entry[5],
                attempts=attempt,
            )
        _recheck_pidfd(pidfd)
    if cross_process_difference:
        raise _refuse(
            "MOUNT_VIEW_MISMATCH", "manager and Harness mount views differ after all attempts"
        )
    raise _refuse("MOUNT_VIEW_UNSTABLE", "mount view changed between reads in every attempt")


def _snapshot(
    manager_root: str,
    service_unit: str,
    queries: _ManagerQueries,
    facts: _ProcessFacts,
    namespace_ids: Mapping[str, NamespaceDeviceInode],
    manager_identity: PhysicalIdentity,
    mount_view: _MountView,
) -> ManagerAnchorSnapshot:
    return ManagerAnchorSnapshot(
        manager_control_group=manager_root,
        user_service_control_group=queries.service.control_group,
        user_manager_init_scope_control_group=queries.init_scope,
        user_service_unit_name=service_unit,
        user_service_main_pid=queries.service.main_pid,
        main_pid_start_time=facts.start_time,
        proc_main_pid_cgroup=facts.cgroup,
        observer_cgroup_namespace=namespace_ids["cgroup"],
        observer_mount_namespace=namespace_ids["mnt"],
        manager_control_group_root_identity=manager_identity,
        cgroup2_mount_id=mount_view.cgroup2_mount_id,
        cgroup2_mount_point=mount_view.cgroup2_mount_point,
        mount_id_set_sha256=mount_view.mount_id_set_sha256,
        mount_count=mount_view.mount_count,
        mountinfo_attempts=mount_view.attempts,
        observed_at=datetime.now(UTC),
    )


def _verify_manager_root_chain(
    directories: Sequence[_OpenedDirectory],
    manager_fd: int,
    manager_root_identity: PhysicalIdentity,
) -> None:
    """Step 4 recheck: the held manager-root chain and descriptor still name the pinned root."""
    try:
        _verify_directory_chain(directories)
        if _identity(manager_root_identity.path, os.fstat(manager_fd)) != manager_root_identity:
            raise _unavailable("manager ControlGroup root descriptor changed")
    except ManagerContextUnavailableError as error:
        raise _as_attestation_error(error, "MANAGER_ROOT_IDENTITY_CHANGED")


async def _capture_stable_snapshot(
    *,
    capsule: RecoveryCapsule,
    manager_root_identity: PhysicalIdentity,
    systemctl_fd: int,
    service_unit: str,
    expected_manager_root: str,
    expected_service: _ServiceProperties,
    manager_fd: int,
    manager_identity: PhysicalIdentity,
    directories: Sequence[_OpenedDirectory],
    runtime_fd: int,
    runtime_directories: Sequence[_OpenedDirectory],
    pidfd: int,
    proc_root: Path,
    proc_reader: _ProcReader,
    namespace_fds: Mapping[str, int],
    namespace_opener: _NamespaceOpener,
    namespace_probe: _NamespaceProbe,
    runner: _QueryRunner,
) -> ManagerAnchorSnapshot:
    """One complete attestation: Harness namespaces, process facts, mount view and managers."""
    namespaces = _reopen_and_check_harness_namespaces(
        namespace_fds, namespace_opener, namespace_probe
    )
    _recheck_pidfd(pidfd)
    facts_before = _read_process_facts(
        expected_service.main_pid, expected_manager_root, proc_root, proc_reader
    )
    mount_view = _attest_mount_view(
        expected_service.main_pid, capsule, proc_root, proc_reader, pidfd
    )
    _verify_manager_root_chain(directories, manager_fd, manager_root_identity)

    queries = await _query_manager_pair(
        capsule,
        systemctl_fd,
        service_unit,
        runtime_fd,
        runtime_directories,
        runner,
    )
    _require_manager_path_equation(queries, expected_manager_root)
    if queries.service != expected_service:
        raise _refuse("MANAGER_PROCESS_UNSTABLE", "systemd manager properties changed")

    facts_after = _read_process_facts(
        expected_service.main_pid, expected_manager_root, proc_root, proc_reader
    )
    namespaces_after = _reopen_and_check_harness_namespaces(
        namespace_fds, namespace_opener, namespace_probe
    )
    _verify_manager_root_chain(directories, manager_fd, manager_root_identity)
    if facts_after != facts_before or namespaces_after != namespaces:
        raise _refuse("MANAGER_PROCESS_UNSTABLE", "manager process identity changed")
    _recheck_pidfd(pidfd)
    return _snapshot(
        expected_manager_root,
        service_unit,
        queries,
        facts_after,
        namespaces_after,
        manager_identity,
        mount_view,
    )


@asynccontextmanager
async def pinned_manager_anchor(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
    _query_runner: _QueryRunner | None = None,
    _proc_reader: _ProcReader | None = None,
    _namespace_opener: _NamespaceOpener | None = None,
    _namespace_probe: _NamespaceProbe | None = None,
    _pidfd_opener: _PidfdOpener | None = None,
    _proc_root: Path = Path("/proc"),
) -> AsyncIterator[PinnedManagerAnchor]:
    """Hold local manager/process descriptors while caller performs read-only checks.

    The default query path uses the pinned `systemctl` binary and a scrubbed environment. Private
    seams exist only for offline tests. A returned snapshot is an observation, not proof of an
    empty process boundary, freshness, lock ownership, or recovery authority. Callers must perform
    exact-unit and cgroup checks inside this context so the pinned descriptors remain live through
    their own final decision. This assumes trusted local system/user-manager endpoints; matching
    ControlGroup paths do not authenticate the D-Bus peer as MainPID.
    """
    checked_intent = validate_process_use_intent(intent, parent, capsule)
    if os.getuid() != capsule.runtime_uid or os.geteuid() != capsule.runtime_uid:
        raise _unavailable("manager observer UID does not match the pinned Runtime UID")
    runner = _run_systemctl_query if _query_runner is None else _query_runner
    proc_reader = _read_proc_file if _proc_reader is None else _proc_reader
    namespace_opener = _namespace_opener or _open_namespace_fd
    namespace_probe = _namespace_probe or _probe_namespace_fd
    pidfd_opener = _pidfd_opener or _open_pidfd
    service_unit = f"user@{capsule.runtime_uid}.service"
    with ExitStack() as stack:
        namespace_fds = _open_harness_namespaces(stack, namespace_opener, namespace_probe)
        systemctl_fd = _open_pinned_systemctl(capsule, stack)
        runtime_directories, runtime_fd = _open_verified_directory(
            capsule.runtime_dir, stack, device=not boot_ids_differ(stored_boot_id, current_boot_id)
        )
        verify_capsule_physical_identities(
            capsule, stored_boot_id=stored_boot_id, current_boot_id=current_boot_id
        )
        queries_before = await _query_manager_pair(
            capsule,
            systemctl_fd,
            service_unit,
            runtime_fd,
            runtime_directories,
            runner,
        )
        service_before = queries_before.service
        expected_root = checked_intent.manager_control_group_root
        _require_manager_path_equation(queries_before, expected_root)

        try:
            directories, manager_fd, manager_identity = _open_manager_root(
                capsule,
                expected_root,
                checked_intent.manager_control_group_root_identity,
                stack,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        except ManagerContextUnavailableError as error:
            raise _as_attestation_error(error, "MANAGER_ROOT_IDENTITY_CHANGED")
        pidfd = pidfd_opener(service_before.main_pid)
        stack.callback(os.close, pidfd)
        _recheck_pidfd(pidfd)

        before = await _capture_stable_snapshot(
            capsule=capsule,
            manager_root_identity=manager_identity,
            systemctl_fd=systemctl_fd,
            service_unit=service_unit,
            expected_manager_root=expected_root,
            expected_service=service_before,
            manager_fd=manager_fd,
            manager_identity=manager_identity,
            directories=directories,
            runtime_fd=runtime_fd,
            runtime_directories=runtime_directories,
            pidfd=pidfd,
            proc_root=_proc_root,
            proc_reader=proc_reader,
            namespace_fds=namespace_fds,
            namespace_opener=namespace_opener,
            namespace_probe=namespace_probe,
            runner=runner,
        )

        async def revalidate() -> ManagerAnchorSnapshot:
            return await _capture_stable_snapshot(
                capsule=capsule,
                manager_root_identity=manager_identity,
                systemctl_fd=systemctl_fd,
                service_unit=service_unit,
                expected_manager_root=expected_root,
                expected_service=service_before,
                manager_fd=manager_fd,
                manager_identity=manager_identity,
                directories=directories,
                runtime_fd=runtime_fd,
                runtime_directories=runtime_directories,
                pidfd=pidfd,
                proc_root=_proc_root,
                proc_reader=proc_reader,
                namespace_fds=namespace_fds,
                namespace_opener=namespace_opener,
                namespace_probe=namespace_probe,
                runner=runner,
            )

        held_fds = (
            systemctl_fd,
            pidfd,
            *namespace_fds.values(),
            manager_fd,
            *(directory.fd for directory in directories),
            runtime_fd,
            *(directory.fd for directory in runtime_directories),
        )
        anchor = PinnedManagerAnchor(
            before=before,
            _capsule_digest=capsule_sha256(capsule),
            _revalidator=revalidate,
            _held_fds=held_fds,
            _release_callback=stack.close,
            _manager_root_stored_boot_id=stored_boot_id,
            _manager_root_current_boot_id=current_boot_id,
            _stop_capability=_ExactUnitStopCapability(
                unit_name=checked_intent.unit_name,
                systemctl_fd=systemctl_fd,
                environment={
                    "PATH": capsule.scope.launcher_path,
                    "XDG_RUNTIME_DIR": capsule.runtime_dir.path,
                },
                timeout=capsule.scope.stop_timeout,
            ),
        )
        try:
            yield anchor
        except BaseException:
            raise
        else:
            if not anchor._closed:
                anchor.after = await anchor.revalidate()
        finally:
            anchor._close()


@asynccontextmanager
async def prelaunch_manager_root(
    capsule: RecoveryCapsuleV2,
    *,
    _query_runner: _QueryRunner | None = None,
    _proc_reader: _ProcReader | None = None,
    _namespace_opener: _NamespaceOpener | None = None,
    _namespace_probe: _NamespaceProbe | None = None,
    _pidfd_opener: _PidfdOpener | None = None,
    _proc_root: Path = Path("/proc"),
) -> AsyncIterator[PrelaunchManagerRoot]:
    """Capture and hold the manager cgroup root before a locator-bearing intent exists."""
    if type(capsule) is not RecoveryCapsuleV2:
        raise _unavailable("prelaunch manager capture requires an exact V2 capsule")
    try:
        checked_capsule = decode_capsule(canonical_capsule_bytes(capsule))
    except (TypeError, ValueError) as error:
        raise _unavailable("prelaunch capsule is invalid", error)
    if type(checked_capsule) is not RecoveryCapsuleV2:
        raise _unavailable("prelaunch manager capture requires an exact V2 capsule")
    if os.getuid() != checked_capsule.runtime_uid or os.geteuid() != checked_capsule.runtime_uid:
        raise _unavailable("manager observer UID does not match the pinned Runtime UID")
    runner = _run_systemctl_query if _query_runner is None else _query_runner
    proc_reader = _read_proc_file if _proc_reader is None else _proc_reader
    namespace_opener = _namespace_opener or _open_namespace_fd
    namespace_probe = _namespace_probe or _probe_namespace_fd
    pidfd_opener = _pidfd_opener or _open_pidfd
    service_unit = f"user@{checked_capsule.runtime_uid}.service"
    with ExitStack() as stack:
        namespace_fds = _open_harness_namespaces(stack, namespace_opener, namespace_probe)
        systemctl_fd = _open_pinned_systemctl(checked_capsule, stack)
        runtime_directories, runtime_fd = _open_verified_directory(
            checked_capsule.runtime_dir, stack
        )
        verify_capsule_physical_identities(checked_capsule)
        queries = await _query_manager_pair(
            checked_capsule,
            systemctl_fd,
            service_unit,
            runtime_fd,
            runtime_directories,
            runner,
        )
        manager_root = queries.user_root
        service = queries.service
        _require_manager_path_equation(queries, manager_root)
        expected_path = str(Path(checked_capsule.cgroup_root.path) / manager_root.lstrip("/"))
        try:
            directories, root_fd = _open_directory_chain(checked_capsule.cgroup_root.path, stack)
            if (
                _identity(checked_capsule.cgroup_root.path, os.fstat(root_fd))
                != checked_capsule.cgroup_root
            ):
                raise _unavailable("capsule cgroup root physical identity changed")
            parent_fd = root_fd
            current_path = checked_capsule.cgroup_root.path.rstrip("/")
            for name in manager_root.strip("/").split("/"):
                if not name:
                    continue
                current_path = f"{current_path}/{name}"
                try:
                    fd = os.open(
                        name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                        dir_fd=parent_fd,
                    )
                except OSError as error:
                    raise _unavailable("cannot open a manager ControlGroup component safely", error)
                stack.callback(os.close, fd)
                directories.append(
                    _OpenedDirectory(
                        fd=fd,
                        path=current_path,
                        parent_fd=parent_fd,
                        name=name,
                        identity=_identity(current_path, os.fstat(fd)),
                    )
                )
                parent_fd = fd
            manager_identity = _identity(expected_path, os.fstat(parent_fd))
        except ManagerContextUnavailableError as error:
            raise _as_attestation_error(error, "MANAGER_ROOT_IDENTITY_CHANGED")
        pidfd = pidfd_opener(service.main_pid)
        stack.callback(os.close, pidfd)
        _recheck_pidfd(pidfd)

        async def capture() -> ManagerAnchorSnapshot:
            return await _capture_stable_snapshot(
                capsule=checked_capsule,
                manager_root_identity=manager_identity,
                systemctl_fd=systemctl_fd,
                service_unit=service_unit,
                expected_manager_root=manager_root,
                expected_service=service,
                manager_fd=parent_fd,
                manager_identity=manager_identity,
                directories=directories,
                runtime_fd=runtime_fd,
                runtime_directories=runtime_directories,
                pidfd=pidfd,
                proc_root=_proc_root,
                proc_reader=proc_reader,
                namespace_fds=namespace_fds,
                namespace_opener=namespace_opener,
                namespace_probe=namespace_probe,
                runner=runner,
            )

        before = await capture()
        anchor = PinnedManagerAnchor(
            before=before,
            _capsule_digest=capsule_sha256(checked_capsule),
            _revalidator=capture,
            _held_fds=(
                systemctl_fd,
                pidfd,
                *namespace_fds.values(),
                parent_fd,
                *(directory.fd for directory in directories),
                runtime_fd,
                *(directory.fd for directory in runtime_directories),
            ),
        )
        try:
            yield PrelaunchManagerRoot(manager_root, manager_identity, anchor)
        finally:
            anchor._closed = True
