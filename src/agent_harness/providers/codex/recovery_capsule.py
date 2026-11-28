"""Offline, immutable Codex recovery capsule contracts and physical capture checks."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from agent_harness.contracts.common import OpaqueId
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.launch import ScopeSettings

MAX_RECOVERY_CAPSULE_BYTES = 1024 * 1024
MAX_RECOVERY_PROFILES = 64
MAX_RECOVERY_PATH_BYTES = 4096
MAX_EXECUTABLE_BYTES = 512 * 1024 * 1024
MAX_PROJECT_PROFILE_MEMBERSHIPS = 16_384
_DIGEST = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
_BinaryIdentity = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$",
    ),
]
_PathText = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=MAX_RECOVERY_PATH_BYTES),
]


def _ascii_path(value: str) -> str:
    try:
        encoded = value.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("path must contain ASCII characters only") from error
    if len(encoded) > MAX_RECOVERY_PATH_BYTES or "\x00" in value:
        raise ValueError("path exceeds the encoded path limit or contains NUL")
    parsed = Path(value)
    if not parsed.is_absolute() or ".." in parsed.parts or str(parsed) != value:
        raise ValueError("path must be absolute and canonical")
    return value


_CanonicalPath = Annotated[_PathText, AfterValidator(_ascii_path)]


class _CapsuleModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class PhysicalIdentity(_CapsuleModel):
    path: _CanonicalPath
    kind: Literal["directory", "file"]
    device: int = Field(ge=0, le=2**63 - 1)
    inode: int = Field(ge=1, le=2**63 - 1)
    owner_uid: int = Field(ge=0, le=2**31 - 1)
    mode: int = Field(ge=0, le=0o7777)
    sha256: _DIGEST | None = None

    @model_validator(mode="after")
    def validate_digest_kind(self) -> PhysicalIdentity:
        if self.kind == "directory" and self.sha256 is not None:
            raise ValueError("directory identities cannot carry a content digest")
        return self


class ExecutableIdentity(_CapsuleModel):
    physical: PhysicalIdentity
    sha256: _DIGEST

    @model_validator(mode="after")
    def validate_file(self) -> ExecutableIdentity:
        if (
            self.physical.kind != "file"
            or self.physical.sha256 != self.sha256
            or not self.physical.mode & 0o111
            or self.physical.mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            raise ValueError("executable identity must bind its file digest")
        return self


class NamedExecutable(_CapsuleModel):
    name: Literal["codex", "systemd_run", "systemctl", "env"]
    identity: ExecutableIdentity


class NamedBusctlExecutable(_CapsuleModel):
    name: Literal["busctl"]
    identity: ExecutableIdentity


class ProfileIdentity(_CapsuleModel):
    profile_id: OpaqueId
    profile_root: PhysicalIdentity
    codex_home: PhysicalIdentity
    home: PhysicalIdentity
    lock: PhysicalIdentity

    @model_validator(mode="after")
    def validate_kinds(self) -> ProfileIdentity:
        if (
            self.profile_root.kind != "directory"
            or self.codex_home.kind != "directory"
            or self.home.kind != "directory"
            or self.lock.kind != "file"
        ):
            raise ValueError("profile root/home must be directories and lock must be a file")
        return self


class ScopeLimits(_CapsuleModel):
    systemd_run: _CanonicalPath
    systemctl: _CanonicalPath
    env_binary: _CanonicalPath
    launcher_path: str = Field(min_length=1, max_length=4096)
    runtime_dir: _CanonicalPath
    cgroup_root: _CanonicalPath
    command_timeout: float = Field(gt=0, le=3600)
    stop_timeout: float = Field(gt=0, le=3600)
    kill_wait: float = Field(gt=0, le=3600)
    join_timeout: float = Field(gt=0, le=3600)
    poll_interval: float = Field(gt=0, le=60)

    @model_validator(mode="after")
    def finite_times(self) -> ScopeLimits:
        values = self.model_dump().values()
        if not all(math.isfinite(value) for value in values if isinstance(value, float)):
            raise ValueError("scope timeouts must be finite")
        if "\x00" in self.launcher_path or "\n" in self.launcher_path:
            raise ValueError("launcher PATH contains a forbidden character")
        try:
            self.launcher_path.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("launcher PATH must be ASCII") from error
        return self


class ClientBounds(_CapsuleModel):
    max_line_bytes: int = Field(ge=1, le=64 * 1024 * 1024)
    stderr_ring_bytes: int = Field(ge=1, le=64 * 1024 * 1024)
    max_buffered_notifications: int = Field(ge=1, le=1_000_000)
    max_pending_calls: int = Field(ge=1, le=1_000_000)
    max_abandoned_calls: int = Field(ge=1, le=1_000_000)
    max_concurrent_server_requests: int = Field(ge=1, le=1_000_000)
    default_call_timeout: float = Field(gt=0, le=86400)
    handshake_timeout: float = Field(gt=0, le=86400)
    server_request_timeout: float = Field(gt=0, le=86400)
    close_grace: float = Field(gt=0, le=86400)
    term_wait: float = Field(gt=0, le=86400)
    kill_wait: float = Field(gt=0, le=86400)
    exit_drain: float = Field(gt=0, le=86400)

    @model_validator(mode="after")
    def finite_times(self) -> ClientBounds:
        values = self.model_dump().values()
        if not all(math.isfinite(value) for value in values if isinstance(value, float)):
            raise ValueError("client timeouts must be finite")
        return self


class RecoveryCapsule(_CapsuleModel):
    format_version: Literal[1]
    provider_id: Literal["codex"]
    runtime_id: OpaqueId
    candidate_generation: int = Field(strict=True, ge=1, le=2**63 - 1)
    adapter_identity: _BinaryIdentity
    cli_identity: _BinaryIdentity
    executables: tuple[NamedExecutable, ...]
    profiles_root: PhysicalIdentity
    profiles: tuple[ProfileIdentity, ...]
    project_profiles: tuple[tuple[OpaqueId, OpaqueId], ...]
    runtime_uid: int = Field(strict=True, ge=0, le=2**31 - 1)
    runtime_username: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]
    user_manager: Literal["systemd-user"]
    runtime_dir: PhysicalIdentity
    cgroup_root: PhysicalIdentity
    scope: ScopeLimits
    client: ClientBounds

    @model_validator(mode="after")
    def validate_sets(self) -> RecoveryCapsule:
        names = tuple(item.name for item in self.executables)
        expected_names = (
            ("codex", "env", "systemctl", "systemd_run")
            if self.format_version == 1
            else ("busctl", "codex", "env", "systemctl", "systemd_run")
        )
        if names != expected_names:
            raise ValueError("capsule executable set is incomplete or unsupported")
        executable_paths = {item.name: item.identity.physical.path for item in self.executables}
        if (
            executable_paths["systemd_run"] != self.scope.systemd_run
            or executable_paths["systemctl"] != self.scope.systemctl
            or executable_paths["env"] != self.scope.env_binary
            or self.runtime_dir.path != self.scope.runtime_dir
            or self.cgroup_root.path != self.scope.cgroup_root
        ):
            raise ValueError("capsule executable or manager paths disagree with scope settings")
        if not 1 <= len(self.profiles) <= MAX_RECOVERY_PROFILES:
            raise ValueError("capsule profile count is outside the supported bound")
        ids = tuple(item.profile_id for item in self.profiles)
        if ids != tuple(sorted(ids)) or len(set(ids)) != len(ids):
            raise ValueError("profiles must be sorted and unique")
        if self.project_profiles != tuple(sorted(set(self.project_profiles))):
            raise ValueError("Project/profile membership must be sorted and unique")
        if not self.project_profiles:
            raise ValueError("Project/profile membership must not be empty")
        if len(self.project_profiles) > MAX_PROJECT_PROFILE_MEMBERSHIPS:
            raise ValueError("Project/profile membership exceeds the supported bound")
        if any(profile_id not in ids for _, profile_id in self.project_profiles):
            raise ValueError("Project membership references an unselected profile")
        for profile in self.profiles:
            profile_root = Path(self.profiles_root.path) / profile.profile_id
            if (
                profile.profile_root.path != str(profile_root)
                or profile.codex_home.path != str(profile_root / "codex")
                or profile.home.path != str(profile_root / "home")
                or profile.lock.path != str(profile_root / "profile.lock")
            ):
                raise ValueError("profile paths do not match the explicit profile layout")
        if self.profiles_root.kind != "directory" or self.runtime_dir.kind != "directory":
            raise ValueError("profiles root and runtime directory must be directories")
        if self.cgroup_root.kind != "directory":
            raise ValueError("cgroup root must be a directory")
        if self.runtime_dir.owner_uid != self.runtime_uid:
            raise ValueError("runtime directory owner does not match runtime UID")
        if self.runtime_dir.mode != 0o700 or self.profiles_root.mode != 0o700:
            raise ValueError("runtime and profile roots must have mode 0700")
        if self.profiles_root.owner_uid != self.runtime_uid:
            raise ValueError("profiles root owner does not match runtime UID")
        if self.cgroup_root.mode & 0o022:
            raise ValueError("cgroup root mode is unsafe")
        for executable in self.executables:
            if executable.identity.physical.owner_uid not in (0, self.runtime_uid):
                raise ValueError("executable owner is neither root nor the runtime UID")
        for profile in self.profiles:
            if (
                profile.profile_root.owner_uid != self.runtime_uid
                or profile.codex_home.owner_uid != self.runtime_uid
                or profile.home.owner_uid != self.runtime_uid
                or profile.lock.owner_uid != self.runtime_uid
                or profile.profile_root.mode != 0o700
                or profile.codex_home.mode != 0o700
                or profile.home.mode != 0o700
                or profile.lock.mode != 0o600
            ):
                raise ValueError("profile path owner or mode is unsafe")
        if "\x00" in self.runtime_username:
            raise ValueError("runtime username contains NUL")
        try:
            self.runtime_username.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("runtime username must be ASCII") from error
        return self


class RecoveryCapsuleV2(RecoveryCapsule):
    """Capability contract for an exact user-unit observer; it grants no observer authority."""

    format_version: Literal[2]  # type: ignore[assignment]
    executables: tuple[NamedExecutable | NamedBusctlExecutable, ...]  # type: ignore[assignment]
    busctl_path: _CanonicalPath
    observer_protocol: Literal["busctl-exact-user-unit-v1"]
    provider_runtime_digest: _DIGEST | None = None
    profile_scope_inventory_protocol: (
        Literal["cgroup-v2-codex-slice-directory-inventory-v1"] | None
    ) = None

    @model_validator(mode="after")
    def validate_v2_binding(self) -> RecoveryCapsuleV2:
        paths = {item.name: item.identity.physical.path for item in self.executables}
        if paths["busctl"] != self.busctl_path:
            raise ValueError("capsule busctl path disagrees with its executable identity")
        return self


Capsule = RecoveryCapsule | RecoveryCapsuleV2


def _validate_capsule(value: object) -> Capsule:
    if not isinstance(value, dict):
        raise ValueError("capsule payload is malformed or non-ASCII")
    version = value.get("format_version")
    if type(version) is not int:
        raise ValueError("capsule format version is unsupported")
    model = {1: RecoveryCapsule, 2: RecoveryCapsuleV2}.get(version)
    if model is None:
        raise ValueError("capsule format version is unsupported")
    if version == 1:
        return RecoveryCapsule.model_validate(value)
    return RecoveryCapsuleV2.model_validate(value)


@dataclass(frozen=True)
class ProfilePaths:
    """Explicit paths for one already provisioned Codex profile."""

    profile_id: str
    profile_root: Path
    codex_home: Path
    home: Path
    lock: Path


class RecoveryCapsuleStore(Protocol):
    """Provider-neutral opaque capsule storage port used by the Codex boundary."""

    def store_generation_capsule(self, runtime_id: str, generation: int, payload: bytes) -> str:
        """Retain opaque bytes and return the computed digest."""

    def get_generation_capsule(self, runtime_id: str, generation: int) -> bytes | None:
        """Read opaque bytes after generic store integrity validation."""


def _json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("capsule JSON contains a duplicate key")
        result[key] = value
    return result


def _freeze_json_arrays(value: object) -> object:
    if isinstance(value, list):
        return tuple(_freeze_json_arrays(item) for item in value)
    if isinstance(value, dict):
        return {key: _freeze_json_arrays(item) for key, item in value.items()}
    return value


def canonical_capsule_bytes(capsule: Capsule) -> bytes:
    if not isinstance(capsule, RecoveryCapsule):
        raise TypeError("capsule must be a RecoveryCapsule")
    capsule = _validate_capsule(capsule.model_dump(mode="python"))
    value = capsule.model_dump(mode="json")
    if type(capsule) is RecoveryCapsuleV2:
        for optional_field in ("provider_runtime_digest", "profile_scope_inventory_protocol"):
            if getattr(capsule, optional_field) is None:
                # Preserve the legacy V2 canonical field set when an additive field is absent.
                value.pop(optional_field)
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )
    if len(payload) > MAX_RECOVERY_CAPSULE_BYTES:
        raise ValueError("capsule payload exceeds the supported size")
    return payload


def capsule_sha256(capsule: Capsule) -> str:
    return hashlib.sha256(canonical_capsule_bytes(capsule)).hexdigest()


def decode_capsule(payload: bytes) -> Capsule:
    if not isinstance(payload, bytes) or len(payload) > MAX_RECOVERY_CAPSULE_BYTES:
        raise ValueError("capsule payload is missing or exceeds the supported size")
    try:
        value = json.loads(payload.decode("ascii"), object_pairs_hook=_json_pairs)
        value = _freeze_json_arrays(value)
        capsule = _validate_capsule(value)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValidationError) as error:
        raise ValueError("capsule payload is malformed or non-ASCII") from error
    if canonical_capsule_bytes(capsule) != payload:
        raise ValueError("capsule payload is not canonical")
    return capsule


def verify_capsule_digest(payload: bytes, expected_sha256: str) -> Capsule:
    capsule = decode_capsule(payload)
    if (
        not isinstance(expected_sha256, str)
        or hashlib.sha256(payload).hexdigest() != expected_sha256
    ):
        raise ValueError("capsule digest mismatch")
    return capsule


def store_recovery_capsule(
    store: RecoveryCapsuleStore,
    runtime_id: str,
    generation: int,
    capsule: Capsule,
) -> str:
    """Validate Codex capsule identity before storing through the opaque generic boundary."""
    if not isinstance(capsule, RecoveryCapsule):
        raise TypeError("capsule must be a RecoveryCapsule")
    if (
        not isinstance(runtime_id, str)
        or type(generation) is not int
        or capsule.runtime_id != runtime_id
        or capsule.candidate_generation != generation
    ):
        raise ValueError("recovery capsule identity does not match storage key")
    payload = canonical_capsule_bytes(capsule)
    digest = hashlib.sha256(payload).hexdigest()
    retained_digest = store.store_generation_capsule(runtime_id, generation, payload)
    if retained_digest != digest:
        raise ValueError("recovery capsule store returned a conflicting digest")
    return digest


def load_recovery_capsule(
    store: RecoveryCapsuleStore,
    runtime_id: str,
    generation: int,
    *,
    expected_sha256: str | None = None,
) -> Capsule | None:
    """Decode canonical bytes and verify key identity plus an optional owner-retained digest."""
    payload = store.get_generation_capsule(runtime_id, generation)
    if payload is None:
        return None
    capsule = (
        decode_capsule(payload)
        if expected_sha256 is None
        else verify_capsule_digest(payload, expected_sha256)
    )
    if capsule.runtime_id != runtime_id or capsule.candidate_generation != generation:
        raise ValueError("stored recovery capsule identity does not match key")
    return capsule


def _canonical_path(path: Path) -> str:
    value = str(path)
    _ascii_path(value)
    return value


def _open_existing(path: Path, *, directory: bool) -> int:
    """Open each existing path component with O_NOFOLLOW; never creates filesystem state."""
    value = _canonical_path(path)
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("no-follow physical identity checks are unsupported")
    parts = Path(value).parts[1:]
    if not parts:
        raise ValueError("filesystem root cannot be captured as a resource")
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW
    if not directory:
        flags |= getattr(os, "O_NONBLOCK", 0)
    current = os.open("/", flags | os.O_DIRECTORY)
    try:
        for index, part in enumerate(parts):
            final = index == len(parts) - 1
            next_flags = flags | (os.O_DIRECTORY if not final or directory else 0)
            next_fd = os.open(part, next_flags, dir_fd=current)
            os.close(current)
            current = next_fd
        return current
    except OSError as error:
        os.close(current)
        raise ValueError("physical path is missing or unsafe") from error


def _snapshot(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        stat.S_IMODE(info.st_mode),
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_nlink,
    )


def _digest_descriptor(fd: int) -> str:
    hasher = hashlib.sha256()
    total = 0
    while True:
        remaining = MAX_EXECUTABLE_BYTES - total
        chunk = os.read(fd, min(1024 * 1024, remaining + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_EXECUTABLE_BYTES:
            raise ValueError("executable exceeds the supported digest bound")
        hasher.update(chunk)
    return hasher.hexdigest()


def _capture_identity(path: Path, *, directory: bool, digest: bool = False) -> PhysicalIdentity:
    fd = _open_existing(path, directory=directory)
    try:
        info = os.fstat(fd)
        expected_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if not expected_type or (not directory and info.st_nlink != 1):
            raise ValueError("physical path has an unsupported type or link count")
        content_digest: str | None = None
        if digest:
            if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or not info.st_mode & 0o111:
                raise ValueError("executable permissions are unsafe")
            if info.st_size > MAX_EXECUTABLE_BYTES:
                raise ValueError("executable exceeds the supported digest bound")
            content_digest = _digest_descriptor(fd)
        after = os.fstat(fd)
        if _snapshot(info) != _snapshot(after):
            raise ValueError("physical path changed while it was inspected")
        named_fd = _open_existing(path, directory=directory)
        try:
            named_before = os.fstat(named_fd)
            if _snapshot(named_before) != _snapshot(after):
                raise ValueError("physical path was replaced while it was inspected")
            if digest and _digest_descriptor(named_fd) != content_digest:
                raise ValueError("physical path content changed while it was inspected")
            named_after = os.fstat(named_fd)
            if _snapshot(named_before) != _snapshot(named_after):
                raise ValueError("physical path changed while it was inspected")
        finally:
            os.close(named_fd)
        confirm_fd = _open_existing(path, directory=directory)
        try:
            confirmed = os.fstat(confirm_fd)
            if _snapshot(confirmed) != _snapshot(named_after):
                raise ValueError("physical path was replaced while it was inspected")
        finally:
            os.close(confirm_fd)
        if _snapshot(os.fstat(fd)) != _snapshot(after):
            raise ValueError("physical path changed while it was inspected")
        return PhysicalIdentity(
            path=_canonical_path(path),
            kind="directory" if directory else "file",
            device=info.st_dev,
            inode=info.st_ino,
            owner_uid=info.st_uid,
            mode=stat.S_IMODE(info.st_mode),
            sha256=content_digest,
        )
    finally:
        os.close(fd)


def capture_executable_identity(path: Path, runtime_uid: int) -> PhysicalIdentity:
    """Capture one capsule executable; the single rule for what capsule capture accepts.

    The path must be canonical and free of symlinks, name a regular file with link count 1 and
    safe execute permissions, and be owned by root or the runtime UID.
    """
    physical = _capture_identity(path, directory=False, digest=True)
    if physical.owner_uid not in (0, runtime_uid):
        raise ValueError("executable owner is neither root nor the runtime UID")
    return physical


def physical_identity_matches(
    actual: PhysicalIdentity, expected: PhysicalIdentity, *, device: bool = True
) -> bool:
    """Return whether a recaptured identity still matches a capsule identity.

    The runtime directory is the per-boot user tmpfs. Its device id changes when that tmpfs is
    mounted again after a reboot, while the inode, owner, and mode stay. Callers rechecking that
    directory pass device=False. A device change on any other path, including the profiles root,
    still mismatches: that is the fence for a state root copied onto another device.
    """
    if not device:
        actual = actual.model_copy(update={"device": expected.device})
    return actual == expected


def attest_manager_root_identity(
    actual: PhysicalIdentity,
    expected: PhysicalIdentity,
    *,
    stored_boot_id: str | None,
    current_boot_id: str | None,
) -> PhysicalIdentity | None:
    """Return the manager ControlGroup identity to pin, or None when it is a refusal.

    A full match is unchanged. If the stored boot id is unchanged, the ControlGroup inode must
    still match: a replacement during the same boot is a refusal. If the boot id changed, a new
    inode is attested only when the cgroup device is unchanged and the directory is the same
    configured path, with the same owner and mode. A changed cgroup device is a refusal. Callers
    refuse an unreadable directory before this comparison. A copied state root stays a refusal
    through the profiles-root device check; this function does not weaken that fence. A boot-id
    change by itself is not a re-attestation.
    """
    if type(actual) is not PhysicalIdentity or type(expected) is not PhysicalIdentity:
        return None
    if actual == expected:
        return actual
    if (
        actual.path != expected.path
        or actual.kind != expected.kind
        or actual.device != expected.device
        or actual.owner_uid != expected.owner_uid
        or actual.mode != expected.mode
        or actual.sha256 != expected.sha256
    ):
        return None
    stored = _canonical_boot_id(stored_boot_id)
    current = _canonical_boot_id(current_boot_id)
    if stored is None or current is None or stored == current:
        return None
    return actual


def _canonical_boot_id(value: object) -> str | None:
    if type(value) is not str:
        return None
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        return None
    canonical = str(parsed)
    if canonical != value:
        return None
    return canonical


def boot_ids_differ(stored_boot_id: str | None, current_boot_id: str | None) -> bool:
    stored = _canonical_boot_id(stored_boot_id)
    current = _canonical_boot_id(current_boot_id)
    return stored is not None and current is not None and stored != current


def _verify_identity(
    expected: PhysicalIdentity, *, digest: bool = False, device: bool = True
) -> None:
    actual = _capture_identity(
        Path(expected.path), directory=expected.kind == "directory", digest=digest
    )
    if not physical_identity_matches(actual, expected, device=device):
        raise ValueError("physical path identity changed")


def capture_recovery_capsule(
    *,
    runtime_id: str,
    candidate_generation: int,
    adapter_identity: str,
    cli_identity: str,
    codex_executable: Path,
    profiles_root: Path,
    profiles: Sequence[ProfilePaths],
    project_profiles: Sequence[tuple[str, str]],
    runtime_uid: int,
    runtime_username: str,
    scope: ScopeSettings,
    client: ClientLimits,
) -> RecoveryCapsule:
    """Capture a capsule only from explicit settings and pre-existing physical paths."""
    if len(profiles) > MAX_RECOVERY_PROFILES:
        raise ValueError("profile count exceeds the supported bound")
    if scope.runtime_dir is None:
        raise ValueError("runtime_dir must be explicit for a recovery capsule")
    root_identity = _capture_identity(profiles_root, directory=True)
    if root_identity.owner_uid != runtime_uid or root_identity.mode != 0o700:
        raise ValueError("profiles root owner or mode is unsafe")
    runtime_identity = _capture_identity(scope.runtime_dir, directory=True)
    if runtime_identity.owner_uid != runtime_uid or runtime_identity.mode != 0o700:
        raise ValueError("runtime directory owner or mode is unsafe")
    cgroup_identity = _capture_identity(scope.cgroup_root, directory=True)
    profile_records: list[ProfileIdentity] = []
    for item in profiles:
        root = _capture_identity(item.profile_root, directory=True)
        codex_home = _capture_identity(item.codex_home, directory=True)
        home = _capture_identity(item.home, directory=True)
        lock = _capture_identity(item.lock, directory=False)
        if any(
            identity.owner_uid != runtime_uid or identity.mode != 0o700
            for identity in (root, codex_home, home)
        ):
            raise ValueError("profile directory owner or mode is unsafe")
        if lock.owner_uid != runtime_uid or lock.mode != 0o600:
            raise ValueError("profile lock owner or mode is unsafe")
        profile_records.append(
            ProfileIdentity(
                profile_id=item.profile_id,
                profile_root=root,
                codex_home=codex_home,
                home=home,
                lock=lock,
            )
        )
    binaries = {
        "codex": codex_executable,
        "systemd_run": scope.systemd_run,
        "systemctl": scope.systemctl,
        "env": scope.env_binary,
    }
    executable_records: dict[str, ExecutableIdentity] = {}
    for name, path in binaries.items():
        physical = capture_executable_identity(path, runtime_uid)
        executable_records[name] = ExecutableIdentity(
            physical=physical, sha256=physical.sha256 or ""
        )
    capsule = RecoveryCapsule(
        format_version=1,
        provider_id="codex",
        runtime_id=runtime_id,
        candidate_generation=candidate_generation,
        adapter_identity=adapter_identity,
        cli_identity=cli_identity,
        executables=(
            NamedExecutable(name="codex", identity=executable_records["codex"]),
            NamedExecutable(name="env", identity=executable_records["env"]),
            NamedExecutable(name="systemctl", identity=executable_records["systemctl"]),
            NamedExecutable(name="systemd_run", identity=executable_records["systemd_run"]),
        ),
        profiles_root=root_identity,
        profiles=tuple(profile_records),
        project_profiles=tuple(project_profiles),
        runtime_uid=runtime_uid,
        runtime_username=runtime_username,
        user_manager="systemd-user",
        runtime_dir=runtime_identity,
        cgroup_root=cgroup_identity,
        scope=ScopeLimits(
            systemd_run=_canonical_path(scope.systemd_run),
            systemctl=_canonical_path(scope.systemctl),
            env_binary=_canonical_path(scope.env_binary),
            launcher_path=scope.launcher_path,
            runtime_dir=_canonical_path(scope.runtime_dir),
            cgroup_root=_canonical_path(scope.cgroup_root),
            command_timeout=scope.command_timeout,
            stop_timeout=scope.stop_timeout,
            kill_wait=scope.kill_wait,
            join_timeout=scope.join_timeout,
            poll_interval=scope.poll_interval,
        ),
        client=ClientBounds(**vars(client)),
    )
    canonical_capsule_bytes(capsule)
    return capsule


def capture_recovery_capsule_v2(
    *,
    runtime_id: str,
    candidate_generation: int,
    adapter_identity: str,
    cli_identity: str,
    codex_executable: Path,
    busctl_executable: Path,
    profiles_root: Path,
    profiles: Sequence[ProfilePaths],
    project_profiles: Sequence[tuple[str, str]],
    runtime_uid: int,
    runtime_username: str,
    scope: ScopeSettings,
    client: ClientLimits,
    observer_protocol: Literal["busctl-exact-user-unit-v1"] = "busctl-exact-user-unit-v1",
    provider_runtime_digest: str | None = None,
    profile_scope_inventory_protocol: (
        Literal["cgroup-v2-codex-slice-directory-inventory-v1"] | None
    ) = None,
) -> RecoveryCapsuleV2:
    """Capture v1 resources plus the physical busctl identity required by exact-unit queries."""
    v1 = capture_recovery_capsule(
        runtime_id=runtime_id,
        candidate_generation=candidate_generation,
        adapter_identity=adapter_identity,
        cli_identity=cli_identity,
        codex_executable=codex_executable,
        profiles_root=profiles_root,
        profiles=profiles,
        project_profiles=project_profiles,
        runtime_uid=runtime_uid,
        runtime_username=runtime_username,
        scope=scope,
        client=client,
    )
    busctl_physical = capture_executable_identity(busctl_executable, v1.runtime_uid)
    busctl = NamedBusctlExecutable(
        name="busctl",
        identity=ExecutableIdentity(physical=busctl_physical, sha256=busctl_physical.sha256 or ""),
    )
    value = v1.model_dump(mode="python")
    value.update(
        format_version=2,
        busctl_path=_canonical_path(busctl_executable),
        observer_protocol=observer_protocol,
        provider_runtime_digest=provider_runtime_digest,
        profile_scope_inventory_protocol=profile_scope_inventory_protocol,
        executables=(busctl, *v1.executables),
    )
    capsule = RecoveryCapsuleV2.model_validate(value)
    canonical_capsule_bytes(capsule)
    return capsule


def verify_capsule_physical_identities(
    capsule: Capsule, *, stored_boot_id: str | None = None, current_boot_id: str | None = None
) -> None:
    """Recheck all capsule resources without following symlinks or creating paths.

    A confirmed boot change permits the runtime directory device id to change. Its inode, owner,
    and mode still have to match. Every other path, including the profiles root, still fails when
    its device id changes.
    """
    _verify_identity(capsule.profiles_root)
    _verify_identity(
        capsule.runtime_dir, device=not boot_ids_differ(stored_boot_id, current_boot_id)
    )
    _verify_identity(capsule.cgroup_root)
    for executable in capsule.executables:
        _verify_identity(executable.identity.physical, digest=True)
    for profile in capsule.profiles:
        _verify_identity(profile.profile_root)
        _verify_identity(profile.codex_home)
        _verify_identity(profile.home)
        _verify_identity(profile.lock)
