"""Typed values for owner-mediated Product process-use requests."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from agent_harness.contracts.runtime import MAX_RUNTIME_GENERATION
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    ExternalAppServerJoinReceipt,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.state.invocations import ProviderInvocationKey

_OPAQUE_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GENERATION_ID = re.compile(r"^[1-9][0-9]*$")


def _require_id(value: object, label: str) -> str:
    if type(value) is not str or len(value) > 64 or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{label} is not a valid opaque identity")
    return value


def _require_digest(value: object, label: str) -> str:
    if type(value) is not str or not _SHA256.fullmatch(value):
        raise ValueError(f"{label} is not a SHA-256 digest")
    return value


def _require_generation_id(value: object) -> str:
    if type(value) is not str or not _GENERATION_ID.fullmatch(value):
        raise ValueError("generation ID must be a canonical positive decimal string")
    if int(value) > MAX_RUNTIME_GENERATION:
        raise ValueError("generation ID is outside the supported Runtime range")
    return value


def _snapshot_argv(value: object) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError("launch argv must be a non-empty sequence of strings")
    result = tuple(value)
    if not result or any(type(item) is not str or not item or "\x00" in item for item in result):
        raise ValueError("launch argv must be a non-empty sequence of valid strings")
    return result


def _snapshot_environment(value: object) -> tuple[tuple[str, str], ...]:
    if isinstance(value, Mapping):
        entries = tuple(value.items())
    elif isinstance(value, (tuple, list)):
        entries = tuple(value)
    else:
        raise ValueError("launch environment must be a mapping or tuple of pairs")
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            raise ValueError("launch environment entries must be two-item pairs")
        key, item = entry[0], entry[1]
        if (
            type(key) is not str
            or not key
            or "=" in key
            or "\x00" in key
            or type(item) is not str
            or "\x00" in item
        ):
            raise ValueError("launch environment contains an invalid entry")
        if key in seen:
            raise ValueError("launch environment contains duplicate keys")
        seen.add(key)
        pairs.append((key, item))
    return tuple(sorted(pairs))


@dataclass(frozen=True, slots=True)
class HeldProfileLockIdentity:
    """Metadata identifying a held lock file; this value carries no lock authority."""

    profile_id: str
    device: int
    inode: int
    uid: int
    file_type: int
    mode: int
    link_count: int

    def __post_init__(self) -> None:
        _require_id(self.profile_id, "profile ID")
        for label, value in (
            ("device", self.device),
            ("inode", self.inode),
            ("uid", self.uid),
            ("file type", self.file_type),
            ("mode", self.mode),
            ("link count", self.link_count),
        ):
            if type(value) is not int or value < 0:
                raise ValueError(f"profile-lock {label} is invalid")
        if self.inode == 0 or self.file_type == 0:
            raise ValueError("profile-lock file identity is invalid")
        if self.link_count != 1:
            raise ValueError("profile-lock link count is invalid")


@dataclass(frozen=True, slots=True)
class _LaunchRequest:
    request_id: str
    runtime_id: str
    generation_id: str
    capsule_digest: str
    provider_id: str
    profile_id: str
    settings_digest: str
    argv: Sequence[str]
    environment: Mapping[str, str] | Sequence[Sequence[str]]
    cwd: str
    profile_lock: HeldProfileLockIdentity

    def __post_init__(self) -> None:
        if type(self) is _LaunchRequest:
            raise TypeError("launch requests must bind Task or quota identity")
        _require_id(self.request_id, "request ID")
        _require_id(self.runtime_id, "Runtime ID")
        _require_generation_id(self.generation_id)
        _require_digest(self.capsule_digest, "capsule digest")
        _require_id(self.provider_id, "provider ID")
        _require_id(self.profile_id, "profile ID")
        _require_digest(self.settings_digest, "settings digest")
        object.__setattr__(self, "argv", _snapshot_argv(self.argv))
        object.__setattr__(self, "environment", _snapshot_environment(self.environment))
        if (
            type(self.cwd) is not str
            or not self.cwd.startswith("/")
            or "\x00" in self.cwd
            or ".." in self.cwd.split("/")
        ):
            raise ValueError("launch working directory must be an absolute normalized path")
        if type(self.profile_lock) is not HeldProfileLockIdentity:
            raise TypeError("request requires exact profile-lock metadata")
        if self.profile_lock.profile_id != self.profile_id:
            raise ValueError("profile-lock identity does not match the pinned profile")


@dataclass(frozen=True, slots=True)
class TaskProcessUseLaunchRequest(_LaunchRequest):
    """One Task launch bound to its complete invocation and exact Attempt plan."""

    invocation_key: ProviderInvocationKey
    attempt_id: str
    plan_digest: str

    def __post_init__(self) -> None:
        super(TaskProcessUseLaunchRequest, self).__post_init__()
        if type(self.invocation_key) is not ProviderInvocationKey:
            raise TypeError("Task request requires an exact ProviderInvocationKey")
        _require_id(self.attempt_id, "Attempt ID")
        if self.attempt_id != self.invocation_key.attempt_id:
            raise ValueError("Attempt ID does not match the invocation key")
        _require_digest(self.plan_digest, "plan digest")


@dataclass(frozen=True, slots=True)
class QuotaProcessUseLaunchRequest(_LaunchRequest):
    """One quota observation launch bound to its exact observation identity."""

    observation_id: str

    def __post_init__(self) -> None:
        super(QuotaProcessUseLaunchRequest, self).__post_init__()
        _require_id(self.observation_id, "quota observation ID")


@dataclass(frozen=True, slots=True)
class ProcessUseLaunchPlacement:
    """Placement reply containing only opaque identity and protocol stream capability."""

    request_id: str
    result_id: str
    streams: AppServerStreams

    def __post_init__(self) -> None:
        _require_id(self.request_id, "request ID")
        _require_id(self.result_id, "result ID")
        if type(self.streams) is not AppServerStreams:
            raise TypeError("placement reply requires restricted AppServerStreams")
        if (
            type(self.streams.stdin) is not AppServerStdin
            or type(self.streams.stdout) is not AppServerReader
            or type(self.streams.stderr) is not AppServerReader
        ):
            raise TypeError("placement reply contains an unrestricted stream endpoint")


ResolutionKind = Literal["FINISH", "ABORT"]
TerminalResolution = Literal["RESOLVED", "UNRESOLVED"]


@dataclass(frozen=True, slots=True)
class ProcessUseResolutionRequest:
    """Child request for parent resolution; it makes no cleanup or emptiness claim."""

    request_id: str
    result_id: str
    resolution: ResolutionKind

    def __post_init__(self) -> None:
        _require_id(self.request_id, "request ID")
        _require_id(self.result_id, "result ID")
        if self.resolution not in ("FINISH", "ABORT") or type(self.resolution) is not str:
            raise ValueError("process-use resolution request is invalid")


@dataclass(frozen=True, slots=True)
class ProcessUseTerminalReply:
    """Parent terminal result, separate from launch placement and without scope claims."""

    request_id: str
    result_id: str
    resolution: TerminalResolution

    def __post_init__(self) -> None:
        _require_id(self.request_id, "request ID")
        _require_id(self.result_id, "result ID")
        if self.resolution not in ("RESOLVED", "UNRESOLVED") or type(self.resolution) is not str:
            raise ValueError("terminal process-use resolution is invalid")


class OwnerProcessUsePort(Protocol):
    """Bounded request/reply boundary serviced by the owning Product task."""

    async def request_launch(
        self,
        request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
        *,
        lock_source: ProfileLock,
    ) -> ProcessUseLaunchPlacement: ...

    async def request_resolution(
        self,
        request: ProcessUseResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt,
    ) -> ProcessUseTerminalReply: ...


__all__ = [
    "HeldProfileLockIdentity",
    "OwnerProcessUsePort",
    "ProcessUseLaunchPlacement",
    "ProcessUseResolutionRequest",
    "ProcessUseTerminalReply",
    "QuotaProcessUseLaunchRequest",
    "TaskProcessUseLaunchRequest",
]
