"""Read-only descriptor-based observations of a pinned cgroup v2 subtree."""

from __future__ import annotations

import os
import re
import stat
import sys
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import Field, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel
from agent_harness.providers.codex.launch import split_unit_name
from agent_harness.providers.codex.process_use import (
    CgroupSubtreeAbsent,
    CgroupSubtreePopulatedEmpty,
    CodexProcessUseIntentV2,
    _CanonicalCgroupPathText,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    PhysicalIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
    attest_manager_root_identity,
)
from agent_harness.state.invocations import ProviderProcessUseIntent

MAX_MOUNTINFO_BYTES = 4 * 1024 * 1024
MAX_CGROUP_EVENTS_BYTES = 4096

_DECIMAL = re.compile(r"^(?:0|[1-9][0-9]*)$")
_POSITIVE_DECIMAL = re.compile(r"^[1-9][0-9]*$")
_EVENT_KEY = re.compile(r"^[a-z][a-z0-9_]*$")
_OPTIONAL_MOUNT_FIELD = re.compile(r"^[A-Za-z0-9_:.=-]+$")
_MOUNT_ESCAPES = {"040": " ", "011": "\t", "012": "\n", "134": "\\"}
# nsfs bind mounts (snapd and docker namespace files) report a pseudo root such as mnt:[4026533445].
_PSEUDO_MOUNT_ROOT = re.compile(r"^[a-z_]+:\[[0-9]+\]$")


class CgroupV2ObservationError(ValueError):
    """The requested local cgroup observation could not be established safely."""


class CgroupSubtreePopulatedNonempty(ContractModel):
    """An exact expected cgroup reports at least one populated descendant."""

    status: Literal["POPULATED_NONEMPTY"]
    control_group: _CanonicalCgroupPathText
    populated: Annotated[int, Field(strict=True, ge=1, le=1)]


type CgroupV2SubtreeObservation = (
    CgroupSubtreeAbsent | CgroupSubtreePopulatedEmpty | CgroupSubtreePopulatedNonempty
)


class CgroupV2SubtreeSnapshot(ContractModel):
    """One exact cgroup observation with the mount identity and timing that bracketed it."""

    observation: CgroupV2SubtreeObservation
    cgroup2_mount_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    cgroup2_mount_point_identity: PhysicalIdentity
    started_at: AwareUtcTimestamp
    completed_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_snapshot(self) -> CgroupV2SubtreeSnapshot:
        if self.completed_at < self.started_at:
            raise ValueError("cgroup observation completion precedes its start")
        if self.cgroup2_mount_point_identity.kind != "directory":
            raise ValueError("cgroup2 mount point identity must be a directory")
        return self


class CgroupV2ProfileScopeEntry(ContractModel):
    """One selected-profile direct scope directory observed below codex.slice."""

    unit_name: str
    identity: PhysicalIdentity

    @model_validator(mode="after")
    def validate_entry(self) -> CgroupV2ProfileScopeEntry:
        try:
            self.unit_name.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("scope unit name must be ASCII") from error
        if not self.unit_name.endswith(".scope") or split_unit_name(self.unit_name) is None:
            raise ValueError("scope unit name is not canonical")
        if self.identity.kind != "directory":
            raise ValueError("scope identity must be a directory")
        return self


class CgroupV2ProfileScopeInventory(ContractModel):
    """Read-only direct-scope inventory; it is not process-absence or recovery evidence."""

    profile_id: str
    entries: tuple[CgroupV2ProfileScopeEntry, ...]
    codex_slice_identity: PhysicalIdentity | None
    cgroup2_mount_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    cgroup2_mount_point_identity: PhysicalIdentity
    started_at: AwareUtcTimestamp
    completed_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_inventory(self) -> CgroupV2ProfileScopeInventory:
        try:
            self.profile_id.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("profile ID must be ASCII") from error
        names = tuple(item.unit_name for item in self.entries)
        if names != tuple(sorted(names)) or len(set(names)) != len(names):
            raise ValueError("scope entries must be sorted and unique")
        for item in self.entries:
            parsed = split_unit_name(item.unit_name)
            if parsed is None or parsed[0] != self.profile_id:
                raise ValueError("scope entry belongs to another profile")
            if self.codex_slice_identity is None:
                raise ValueError("absent codex.slice cannot contain scope entries")
            if item.identity.path != f"{self.codex_slice_identity.path}/{item.unit_name}":
                raise ValueError("scope entry path is outside codex.slice")
        if self.completed_at < self.started_at:
            raise ValueError("inventory completion precedes its start")
        if self.cgroup2_mount_point_identity.kind != "directory":
            raise ValueError("cgroup2 mount point identity must be a directory")
        if self.codex_slice_identity is not None and self.codex_slice_identity.kind != "directory":
            raise ValueError("codex.slice identity must be a directory")
        return self


@dataclass(frozen=True)
class _MountInfoEntry:
    mount_id: int
    parent_id: int
    major: int
    minor: int
    root: str
    mount_point: str
    mount_options: tuple[str, ...]
    optional_fields: tuple[str, ...]
    filesystem: str
    source: str
    super_options: tuple[str, ...]


@dataclass(frozen=True)
class _OpenedDirectory:
    fd: int
    path: str
    parent_fd: int | None
    name: str | None
    identity: PhysicalIdentity


@dataclass(frozen=True)
class _MissingDirectory:
    parent_fd: int
    name: str


@dataclass(frozen=True)
class _OpenedFile:
    fd: int
    parent_fd: int
    name: str
    device: int
    inode: int
    mode: int
    owner_uid: int


@dataclass(frozen=True)
class _InventoryChild:
    name: str
    kind: Literal["directory", "file"]
    device: int
    inode: int
    mode: int
    owner_uid: int


def _unresolved(message: str, error: BaseException | None = None) -> CgroupV2ObservationError:
    result = CgroupV2ObservationError(message)
    if error is not None:
        result.__cause__ = error
    return result


def _decode_mount_path(value: str) -> str:
    decoded: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if char != "\\":
            if ord(char) < 0x20 or ord(char) == 0x7F:
                raise _unresolved("mountinfo path contains an unescaped control character")
            decoded.append(char)
            index += 1
            continue
        escape = value[index + 1 : index + 4]
        if len(escape) != 3 or escape not in _MOUNT_ESCAPES:
            raise _unresolved("mountinfo path contains an unsupported escape")
        decoded.append(_MOUNT_ESCAPES[escape])
        index += 4
    result = "".join(decoded)
    path = PurePosixPath(result)
    if not path.is_absolute() or str(path) != result or ".." in path.parts or "\x00" in result:
        raise _unresolved("mountinfo path is not canonical")
    return result


def _parse_options(value: str) -> tuple[str, ...]:
    options = tuple(value.split(","))
    if not options or any(not item for item in options) or len(set(options)) != len(options):
        raise _unresolved("mountinfo contains malformed or duplicate options")
    return options


def _parse_mountinfo(payload: bytes | str) -> tuple[_MountInfoEntry, ...]:
    if isinstance(payload, bytes):
        if len(payload) > MAX_MOUNTINFO_BYTES:
            raise _unresolved("mountinfo exceeds the supported size")
        try:
            text = payload.decode("ascii")
        except UnicodeDecodeError as error:
            raise _unresolved("mountinfo is not ASCII", error)
    elif isinstance(payload, str):
        try:
            encoded = payload.encode("ascii")
        except UnicodeEncodeError as error:
            raise _unresolved("mountinfo is not ASCII", error)
        if len(encoded) > MAX_MOUNTINFO_BYTES:
            raise _unresolved("mountinfo exceeds the supported size")
        text = payload
    else:
        raise _unresolved("mountinfo source returned an unsupported value")
    if not text or "\x00" in text or "\r" in text:
        raise _unresolved("mountinfo is empty or malformed")

    entries: list[_MountInfoEntry] = []
    mount_ids: set[int] = set()
    for line in text.splitlines():
        fields = line.split(" ")
        if not line or any(not field for field in fields):
            raise _unresolved("mountinfo contains a blank or malformed line")
        separators = [index for index, field in enumerate(fields) if field == "-"]
        if len(separators) != 1:
            raise _unresolved("mountinfo line must contain exactly one separator")
        separator = separators[0]
        if separator < 6 or len(fields) - separator - 1 != 3:
            raise _unresolved("mountinfo line has an unsupported field count")

        mount_id_text, parent_id_text, device_text = fields[:3]
        if not _POSITIVE_DECIMAL.fullmatch(mount_id_text) or not _POSITIVE_DECIMAL.fullmatch(
            parent_id_text
        ):
            raise _unresolved("mountinfo IDs are malformed")
        device_parts = device_text.split(":")
        if len(device_parts) != 2 or any(not _DECIMAL.fullmatch(part) for part in device_parts):
            raise _unresolved("mountinfo device number is malformed")
        mount_id = int(mount_id_text)
        if mount_id in mount_ids:
            raise _unresolved("mountinfo contains a duplicate mount ID")
        mount_ids.add(mount_id)

        root = (
            fields[3] if _PSEUDO_MOUNT_ROOT.fullmatch(fields[3]) else _decode_mount_path(fields[3])
        )
        mount_point = _decode_mount_path(fields[4])
        mount_options = _parse_options(fields[5])
        optional_fields = tuple(fields[6:separator])
        if any(not _OPTIONAL_MOUNT_FIELD.fullmatch(item) for item in optional_fields):
            raise _unresolved("mountinfo contains an unsupported optional field")

        filesystem, source, super_options_text = fields[separator + 1 :]
        if not filesystem:
            raise _unresolved("mountinfo filesystem type is empty")
        source = _decode_mount_path(source) if source.startswith("/") else source
        super_options = _parse_options(super_options_text)
        entries.append(
            _MountInfoEntry(
                mount_id=mount_id,
                parent_id=int(parent_id_text),
                major=int(device_parts[0]),
                minor=int(device_parts[1]),
                root=root,
                mount_point=mount_point,
                mount_options=mount_options,
                optional_fields=optional_fields,
                filesystem=filesystem,
                source=source,
                super_options=super_options,
            )
        )
    if not entries:
        raise _unresolved("mountinfo has no entries")
    return tuple(entries)


def _read_mountinfo() -> bytes:
    if sys.platform != "linux":
        raise _unresolved("cgroup v2 observation requires Linux")
    flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open("/proc/self/mountinfo", flags)
    except OSError as error:
        raise _unresolved("cannot read the fixed mountinfo source", error)
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_MOUNTINFO_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_MOUNTINFO_BYTES:
                raise _unresolved("mountinfo exceeds the supported size")
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as error:
        raise _unresolved("cannot read the fixed mountinfo source", error)
    finally:
        os.close(fd)


def _select_cgroup2_mount(
    entries: tuple[_MountInfoEntry, ...],
    mount_point: str,
    root_stat: os.stat_result,
) -> _MountInfoEntry:
    nested_prefix = mount_point.rstrip("/") + "/"
    if any(entry.mount_point.startswith(nested_prefix) for entry in entries):
        raise _unresolved("nested mount below the pinned cgroup root is unsupported")
    at_path = [entry for entry in entries if entry.mount_point == mount_point]
    if len(at_path) != 1:
        raise _unresolved("cgroup root mountpoint is missing or ambiguous")
    entry = at_path[0]
    expected_device = f"{os.major(root_stat.st_dev)}:{os.minor(root_stat.st_dev)}"
    if entry.filesystem != "cgroup2" or entry.root != "/":
        raise _unresolved("cgroup root is not a full-root cgroup2 mount")
    if f"{entry.major}:{entry.minor}" != expected_device:
        raise _unresolved("cgroup2 mount device does not match the pinned root")
    return entry


def _physical_identity(path: str, info: os.stat_result) -> PhysicalIdentity:
    if not stat.S_ISDIR(info.st_mode):
        raise _unresolved("opened cgroup path is not a directory")
    return PhysicalIdentity(
        path=path,
        kind="directory",
        device=info.st_dev,
        inode=info.st_ino,
        owner_uid=info.st_uid,
        mode=stat.S_IMODE(info.st_mode),
    )


def _directory_flags() -> int:
    required = ("O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC")
    if sys.platform != "linux" or any(not hasattr(os, flag) for flag in required):
        raise _unresolved("safe descriptor-based cgroup traversal is unsupported")
    return (
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | getattr(os, "O_NONBLOCK", 0)
    )


def _open_directory_chain(
    path: str,
    stack: ExitStack,
) -> tuple[list[_OpenedDirectory], int]:
    parsed = PurePosixPath(path)
    if not parsed.is_absolute() or str(parsed) != path or ".." in parsed.parts:
        raise _unresolved("cgroup directory path is not canonical")
    try:
        path.encode("ascii")
    except UnicodeEncodeError as error:
        raise _unresolved("cgroup directory path is not ASCII", error)

    flags = _directory_flags()
    try:
        root_fd = os.open("/", flags)
    except OSError as error:
        raise _unresolved("cannot open the filesystem root safely", error)
    stack.callback(os.close, root_fd)
    root_info = os.fstat(root_fd)
    opened = [_OpenedDirectory(root_fd, "/", None, None, _physical_identity("/", root_info))]
    parent_fd = root_fd
    current_path = ""
    for name in parsed.parts[1:]:
        current_path = f"{current_path}/{name}"
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except OSError as error:
            raise _unresolved("cannot open cgroup path component safely", error)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        opened.append(
            _OpenedDirectory(
                fd,
                current_path,
                parent_fd,
                name,
                _physical_identity(current_path, info),
            )
        )
        parent_fd = fd
    return opened, parent_fd


def _open_relative_directory_chain(
    start_fd: int,
    start_path: str,
    components: tuple[str, ...],
    stack: ExitStack,
    *,
    allow_absent_last: bool = False,
) -> tuple[list[_OpenedDirectory], int | None, _MissingDirectory | None]:
    flags = _directory_flags()
    opened: list[_OpenedDirectory] = []
    parent_fd = start_fd
    current_path = start_path.rstrip("/")
    for index, name in enumerate(components):
        if not name or name in {".", ".."} or "/" in name or "\x00" in name:
            raise _unresolved("cgroup path component is invalid")
        path = f"{current_path}/{name}" if current_path else f"/{name}"
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except FileNotFoundError as error:
            if allow_absent_last and index == len(components) - 1:
                missing = _MissingDirectory(parent_fd, name)
                return opened, None, missing
            raise _unresolved("required manager ControlGroup directory is missing", error)
        except OSError as error:
            raise _unresolved("cannot open cgroup directory component safely", error)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        opened.append(_OpenedDirectory(fd, path, parent_fd, name, _physical_identity(path, info)))
        parent_fd = fd
        current_path = path
    return opened, parent_fd, None


def _accept_manager_root_identity(
    actual: PhysicalIdentity,
    expected: PhysicalIdentity,
    *,
    stored_boot_id: str | None,
    current_boot_id: str | None,
) -> PhysicalIdentity:
    accepted = attest_manager_root_identity(
        actual,
        expected,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )
    if accepted is None:
        raise _unresolved("manager ControlGroup root identity changed")
    return accepted


def _identity_for_expected_path(
    path: str,
    fd: int,
    expected: PhysicalIdentity,
) -> None:
    try:
        actual = _physical_identity(path, os.fstat(fd))
    except OSError as error:
        raise _unresolved("cannot inspect pinned cgroup directory", error)
    if actual != expected:
        raise _unresolved("pinned cgroup directory identity does not match its contract")


def _verify_opened_directories(directories: list[_OpenedDirectory]) -> None:
    for directory in directories:
        try:
            descriptor_identity = _physical_identity(directory.path, os.fstat(directory.fd))
            if descriptor_identity != directory.identity:
                raise _unresolved("opened cgroup directory changed during observation")
            if directory.parent_fd is not None and directory.name is not None:
                named_info = os.stat(
                    directory.name,
                    dir_fd=directory.parent_fd,
                    follow_symlinks=False,
                )
                named_identity = _physical_identity(directory.path, named_info)
                if named_identity != directory.identity:
                    raise _unresolved("cgroup directory path was replaced during observation")
        except OSError as error:
            raise _unresolved("cannot recheck an opened cgroup directory", error)


def _verify_still_missing(missing: _MissingDirectory) -> None:
    try:
        os.stat(missing.name, dir_fd=missing.parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    except OSError as error:
        raise _unresolved("cannot recheck missing cgroup directory", error)
    raise _unresolved("cgroup directory appeared during observation")


def _parse_cgroup_events(payload: bytes) -> int:
    if len(payload) > MAX_CGROUP_EVENTS_BYTES:
        raise _unresolved("cgroup.events exceeds the supported size")
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError as error:
        raise _unresolved("cgroup.events is not ASCII", error)
    if not text or "\x00" in text or not text.endswith("\n"):
        raise _unresolved("cgroup.events is malformed")
    keys: set[str] = set()
    populated: int | None = None
    lines = text[:-1].split("\n")
    for line in lines:
        parts = line.split(" ")
        if len(parts) != 2 or not _EVENT_KEY.fullmatch(parts[0]) or parts[1] not in {"0", "1"}:
            raise _unresolved("cgroup.events contains a malformed entry")
        key, value = parts
        if key in keys:
            raise _unresolved("cgroup.events contains a duplicate key")
        keys.add(key)
        if key == "populated":
            populated = int(value)
    if populated is None:
        raise _unresolved("cgroup.events has no populated key")
    return populated


def _read_events(
    unit_fd: int, expected_control_group: str, stack: ExitStack
) -> tuple[CgroupV2SubtreeObservation, _OpenedFile]:
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open("cgroup.events", flags, dir_fd=unit_fd)
    except OSError as error:
        raise _unresolved("cannot open exact cgroup.events safely", error)
    stack.callback(os.close, fd)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise _unresolved("cgroup.events is not a regular file")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(1024, MAX_CGROUP_EVENTS_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_CGROUP_EVENTS_BYTES:
                raise _unresolved("cgroup.events exceeds the supported size")
            chunks.append(chunk)
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_mode, before.st_uid) != (
            after.st_dev,
            after.st_ino,
            after.st_mode,
            after.st_uid,
        ):
            raise _unresolved("cgroup.events changed during observation")
        try:
            named = os.stat("cgroup.events", dir_fd=unit_fd, follow_symlinks=False)
        except OSError as error:
            raise _unresolved("cannot recheck cgroup.events path", error)
        if not stat.S_ISREG(named.st_mode) or (named.st_dev, named.st_ino) != (
            after.st_dev,
            after.st_ino,
        ):
            raise _unresolved("cgroup.events path was replaced during observation")
        populated = _parse_cgroup_events(b"".join(chunks))
    except OSError as error:
        raise _unresolved("cannot read exact cgroup.events", error)
    if populated == 0:
        result: CgroupV2SubtreeObservation = CgroupSubtreePopulatedEmpty(
            status="POPULATED", control_group=expected_control_group, populated=0
        )
    else:
        result = CgroupSubtreePopulatedNonempty(
            status="POPULATED_NONEMPTY", control_group=expected_control_group, populated=1
        )
    return result, _OpenedFile(
        fd=fd,
        parent_fd=unit_fd,
        name="cgroup.events",
        device=after.st_dev,
        inode=after.st_ino,
        mode=after.st_mode,
        owner_uid=after.st_uid,
    )


def _verify_opened_file(opened: _OpenedFile) -> None:
    try:
        descriptor = os.fstat(opened.fd)
        named = os.stat(opened.name, dir_fd=opened.parent_fd, follow_symlinks=False)
    except OSError as error:
        raise _unresolved("cannot recheck cgroup.events descriptor", error)
    expected = (opened.device, opened.inode, opened.mode, opened.owner_uid)
    for info in (descriptor, named):
        if (
            not stat.S_ISREG(info.st_mode)
            or (
                info.st_dev,
                info.st_ino,
                info.st_mode,
                info.st_uid,
            )
            != expected
        ):
            raise _unresolved("cgroup.events changed during observation")


def _mountinfo_entries(source: Callable[[], bytes | str] | None) -> tuple[_MountInfoEntry, ...]:
    try:
        payload = _read_mountinfo() if source is None else source()
    except CgroupV2ObservationError:
        raise
    except OSError as error:
        raise _unresolved("mountinfo source failed", error)
    return _parse_mountinfo(payload)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _observe_cgroup_v2_subtree(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
    _mountinfo_source: Callable[[], bytes | str] | None = None,
) -> tuple[CgroupV2SubtreeObservation, _MountInfoEntry, PhysicalIdentity]:
    """Read local cgroup v2 facts under the exact retained ControlGroup path.

    The private mountinfo source is a test seam. Production always reads
    `/proc/self/mountinfo`. This observes cgroup filesystem state only; it does not prove systemd
    manager mapping, process absence, observation freshness, lock ownership, or recovery authority.
    """
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_CLOEXEC"):
        raise _unresolved("safe cgroup observation flags are unavailable")
    checked_intent = validate_process_use_intent(intent, parent, capsule)
    root_path = capsule.cgroup_root.path
    manager_root = checked_intent.manager_control_group_root
    expected_manager_identity = checked_intent.manager_control_group_root_identity
    expected_control_group = checked_intent.expected_control_group

    with ExitStack() as stack:
        root_directories, root_fd = _open_directory_chain(root_path, stack)
        root_identity = _physical_identity(root_path, os.fstat(root_fd))
        if root_identity != capsule.cgroup_root:
            raise _unresolved("capsule cgroup root identity does not match the opened root")
        first_entries = _mountinfo_entries(_mountinfo_source)
        first_mount = _select_cgroup2_mount(first_entries, root_path, os.fstat(root_fd))

        manager_components = tuple(manager_root.split("/")[1:])
        manager_directories, manager_fd, missing_manager = _open_relative_directory_chain(
            root_fd,
            root_path,
            manager_components,
            stack,
        )
        if missing_manager is not None or manager_fd is None:
            raise _unresolved("manager ControlGroup root is unresolved")
        manager_identity = _accept_manager_root_identity(
            _physical_identity(expected_manager_identity.path, os.fstat(manager_fd)),
            expected_manager_identity,
            stored_boot_id=stored_boot_id,
            current_boot_id=current_boot_id,
        )

        result: CgroupV2SubtreeObservation
        opened_events: _OpenedFile | None = None
        missing_path: _MissingDirectory | None = None
        slice_directories, slice_fd, missing_path = _open_relative_directory_chain(
            manager_fd,
            expected_manager_identity.path,
            ("codex.slice",),
            stack,
            allow_absent_last=True,
        )
        if missing_path is not None:
            result = CgroupSubtreeAbsent(status="ABSENT", control_group=expected_control_group)
        elif slice_fd is None:
            raise _unresolved("codex.slice could not be resolved")
        else:
            unit_directories, unit_fd, missing_path = _open_relative_directory_chain(
                slice_fd,
                f"{expected_manager_identity.path}/codex.slice",
                (checked_intent.unit_component,),
                stack,
                allow_absent_last=True,
            )
            if missing_path is not None:
                result = CgroupSubtreeAbsent(status="ABSENT", control_group=expected_control_group)
            elif unit_fd is None:
                raise _unresolved("exact Codex unit cgroup could not be resolved")
            else:
                result, opened_events = _read_events(
                    unit_fd,
                    expected_control_group,
                    stack,
                )

        second_entries = _mountinfo_entries(_mountinfo_source)
        second_mount = _select_cgroup2_mount(second_entries, root_path, os.fstat(root_fd))
        if second_mount != first_mount:
            raise _unresolved("cgroup2 mount identity changed during observation")
        _verify_opened_directories(
            root_directories
            + manager_directories
            + slice_directories
            + ([] if missing_path is not None else unit_directories)
        )
        if missing_path is not None:
            _verify_still_missing(missing_path)
        _identity_for_expected_path(root_path, root_fd, capsule.cgroup_root)
        _identity_for_expected_path(manager_identity.path, manager_fd, manager_identity)
        if opened_events is not None:
            _verify_opened_file(opened_events)
        return result, first_mount, root_identity


def observe_cgroup_v2_subtree(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
    _mountinfo_source: Callable[[], bytes | str] | None = None,
) -> CgroupV2SubtreeObservation:
    """Read only the typed result of one exact cgroup v2 subtree observation."""
    observation, _, _ = _observe_cgroup_v2_subtree(
        intent,
        parent,
        capsule,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
        _mountinfo_source=_mountinfo_source,
    )
    return observation


def observe_cgroup_v2_subtree_snapshot(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
    _mountinfo_source: Callable[[], bytes | str] | None = None,
    _clock: Callable[[], datetime] | None = None,
) -> CgroupV2SubtreeSnapshot:
    """Retain mount metadata and timing from the same validated filesystem observation.

    This is a local filesystem observation only. The returned snapshot does not establish systemd
    mapping, freshness outside its own bracket, process absence, or recovery authority.
    """
    clock = _utc_now if _clock is None else _clock
    started_at = clock()
    observation, mount, mount_point_identity = _observe_cgroup_v2_subtree(
        intent,
        parent,
        capsule,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
        _mountinfo_source=_mountinfo_source,
    )
    completed_at = clock()
    return CgroupV2SubtreeSnapshot(
        observation=observation,
        cgroup2_mount_id=mount.mount_id,
        cgroup2_mount_point_identity=mount_point_identity,
        started_at=started_at,
        completed_at=completed_at,
    )


def observe_cgroup_v2_profile_scope_inventory(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsuleV2,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
    _mountinfo_source: Callable[[], bytes | str] | None = None,
    _directory_lister: Callable[[int], list[str]] | None = None,
    _clock: Callable[[], datetime] | None = None,
) -> CgroupV2ProfileScopeInventory:
    """Observe direct Harness scope directories for one profile under codex.slice.

    This inventory is a filesystem observation only. It does not establish process absence,
    journal consistency, systemd unit identity, or recovery authority.
    """
    if (
        type(capsule) is not RecoveryCapsuleV2
        or capsule.profile_scope_inventory_protocol
        != "cgroup-v2-codex-slice-directory-inventory-v1"
    ):
        raise ValueError("capsule does not carry the required scope inventory capability")
    checked_intent = validate_process_use_intent(intent, parent, capsule)
    root_path = capsule.cgroup_root.path
    manager_identity = checked_intent.manager_control_group_root_identity
    manager_path = checked_intent.manager_control_group_root
    mountinfo_source = _read_mountinfo if _mountinfo_source is None else _mountinfo_source
    directory_lister = os.listdir if _directory_lister is None else _directory_lister
    clock = _utc_now if _clock is None else _clock
    started_at = clock()

    with ExitStack() as stack:
        root_directories, root_fd = _open_directory_chain(root_path, stack)
        _identity_for_expected_path(root_path, root_fd, capsule.cgroup_root)
        first_mount = _select_cgroup2_mount(
            _mountinfo_entries(mountinfo_source), root_path, os.fstat(root_fd)
        )
        manager_components = tuple(manager_path.split("/")[1:])
        manager_directories, manager_fd, missing = _open_relative_directory_chain(
            root_fd, root_path, manager_components, stack
        )
        if manager_fd is None or missing is not None:
            raise _unresolved("manager ControlGroup root is unresolved")
        manager_identity = _accept_manager_root_identity(
            _physical_identity(manager_identity.path, os.fstat(manager_fd)),
            manager_identity,
            stored_boot_id=stored_boot_id,
            current_boot_id=current_boot_id,
        )
        slice_directories, slice_fd, missing_slice = _open_relative_directory_chain(
            manager_fd,
            manager_identity.path,
            ("codex.slice",),
            stack,
            allow_absent_last=True,
        )

        opened_children: list[_OpenedDirectory] = []
        inventory_children: list[_InventoryChild] = []
        selected: list[CgroupV2ProfileScopeEntry] = []
        slice_identity: PhysicalIdentity | None = None
        first_listing: tuple[str, ...] | None = None
        if missing_slice is None:
            if slice_fd is None:
                raise _unresolved("codex.slice could not be resolved")
            slice_path = f"{manager_identity.path}/codex.slice"
            slice_identity = _physical_identity(slice_path, os.fstat(slice_fd))
            if slice_identity.device != capsule.cgroup_root.device:
                raise _unresolved(
                    "codex.slice is on a different device than the pinned cgroup2 root"
                )
            first_listing = _inventory_listing(directory_lister, slice_fd)
            for name in first_listing:
                try:
                    info = os.stat(name, dir_fd=slice_fd, follow_symlinks=False)
                except OSError as error:
                    raise _unresolved("cannot inspect codex.slice entry", error)
                if info.st_dev != capsule.cgroup_root.device:
                    raise _unresolved("codex.slice entry is on a different device")
                if stat.S_ISREG(info.st_mode):
                    if name.startswith("agent-harness-"):
                        raise _unresolved("Harness scope name refers to a non-directory entry")
                    inventory_children.append(_inventory_child(name, "file", info))
                    continue
                if not stat.S_ISDIR(info.st_mode):
                    raise _unresolved("codex.slice contains a symlink or special entry")
                if not name.endswith(".scope"):
                    raise _unresolved("codex.slice contains an unsupported child directory")
                parsed = split_unit_name(name)
                if parsed is None:
                    raise _unresolved("codex.slice contains a malformed Harness scope name")
                inventory_children.append(_inventory_child(name, "directory", info))
                path = f"{slice_path}/{name}"
                try:
                    child_fd = os.open(name, _directory_flags(), dir_fd=slice_fd)
                except OSError as error:
                    raise _unresolved("cannot open scope directory without following links", error)
                stack.callback(os.close, child_fd)
                opened = _OpenedDirectory(
                    child_fd, path, slice_fd, name, _physical_identity(path, os.fstat(child_fd))
                )
                if opened.identity.device != capsule.cgroup_root.device:
                    raise _unresolved("scope directory is on a different device than cgroup2 root")
                if opened.identity != _physical_identity(path, info):
                    raise _unresolved("scope directory was replaced while being opened")
                opened_children.append(opened)
                if parsed[0] == checked_intent.profile_id:
                    selected.append(
                        CgroupV2ProfileScopeEntry(unit_name=name, identity=opened.identity)
                    )

        second_entries = _mountinfo_entries(mountinfo_source)
        second_mount = _select_cgroup2_mount(second_entries, root_path, os.fstat(root_fd))
        if second_mount != first_mount:
            raise _unresolved("cgroup2 mount identity changed during inventory")
        if missing_slice is not None:
            _verify_still_missing(missing_slice)
        else:
            if slice_fd is None or first_listing is None:
                raise _unresolved("codex.slice inventory was not established")
            if _inventory_listing(directory_lister, slice_fd) != first_listing:
                raise _unresolved("codex.slice directory listing changed during inventory")
            _verify_inventory_children(slice_fd, inventory_children, capsule.cgroup_root.device)
        _verify_opened_directories(
            root_directories + manager_directories + slice_directories + opened_children
        )
        _identity_for_expected_path(root_path, root_fd, capsule.cgroup_root)
        _identity_for_expected_path(manager_identity.path, manager_fd, manager_identity)
        completed_at = clock()

    return CgroupV2ProfileScopeInventory(
        profile_id=checked_intent.profile_id,
        entries=tuple(sorted(selected, key=lambda item: item.unit_name)),
        codex_slice_identity=slice_identity,
        cgroup2_mount_id=first_mount.mount_id,
        cgroup2_mount_point_identity=capsule.cgroup_root,
        started_at=started_at,
        completed_at=completed_at,
    )


def _inventory_listing(lister: Callable[[int], list[str]], directory_fd: int) -> tuple[str, ...]:
    try:
        names = lister(directory_fd)
    except OSError as error:
        raise _unresolved("cannot list codex.slice directory", error)
    if not isinstance(names, list):
        raise _unresolved("codex.slice listing returned an unsupported value")
    for name in names:
        if not isinstance(name, str) or not name or name in {".", ".."} or "/" in name:
            raise _unresolved("codex.slice listing contains an invalid name")
        try:
            name.encode("ascii")
        except UnicodeEncodeError as error:
            raise _unresolved("codex.slice listing contains a non-ASCII name", error)
    if len(names) != len(set(names)):
        raise _unresolved("codex.slice listing contains duplicate names")
    return tuple(sorted(names))


def _inventory_child(
    name: str, kind: Literal["directory", "file"], info: os.stat_result
) -> _InventoryChild:
    return _InventoryChild(
        name=name,
        kind=kind,
        device=info.st_dev,
        inode=info.st_ino,
        mode=info.st_mode,
        owner_uid=info.st_uid,
    )


def _verify_inventory_children(
    directory_fd: int, children: list[_InventoryChild], expected_device: int
) -> None:
    for child in children:
        try:
            info = os.stat(child.name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as error:
            raise _unresolved("cannot recheck codex.slice entry", error)
        expected_type = (
            stat.S_ISDIR(info.st_mode) if child.kind == "directory" else stat.S_ISREG(info.st_mode)
        )
        if (
            not expected_type
            or info.st_dev != expected_device
            or (info.st_dev, info.st_ino, info.st_mode, info.st_uid)
            != (child.device, child.inode, child.mode, child.owner_uid)
        ):
            raise _unresolved("codex.slice entry changed during inventory")
