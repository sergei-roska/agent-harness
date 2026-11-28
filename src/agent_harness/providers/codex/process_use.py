"""Strict offline Codex process-use intent and observation payload contracts."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.providers.codex.launch import unit_name
from agent_harness.providers.codex.recovery_capsule import (
    MAX_RECOVERY_CAPSULE_BYTES,
    NamedBusctlExecutable,
    NamedExecutable,
    PhysicalIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
    attest_manager_root_identity,
    capsule_sha256,
)
from agent_harness.state.invocations import (
    ProviderInvocationKey,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUseRecord,
)

MAX_PROCESS_USE_PAYLOAD_BYTES = MAX_RECOVERY_CAPSULE_BYTES
_PROCESS_USE_PREFIX = "codex.process-use."
_TOKEN_PATTERN = re.compile(r"^p[0-9a-f]{32}$")
_DIGEST = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_InvocationID = Annotated[
    str,
    StringConstraints(strict=True, min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$"),
]
_VersionOne = Annotated[int, Field(strict=True, ge=1, le=1)]
_VersionTwo = Annotated[int, Field(strict=True, ge=2, le=2)]
_ExactZero = Annotated[int, Field(strict=True, ge=0, le=0)]


def _validate_cgroup_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not path.is_absolute()
        or value == "/"
        or value.startswith("//")
        or str(path) != value
        or ".." in path.parts
        or "\x00" in value
    ):
        raise ValueError("ControlGroup path must be canonical and absolute")
    try:
        value.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("ControlGroup path must be ASCII") from error
    return value


_CanonicalCgroupPathText = Annotated[
    str,
    StringConstraints(strict=True, min_length=2, max_length=4096),
    AfterValidator(_validate_cgroup_path),
]


@dataclass(frozen=True)
class ProcessUseUnitIdentity:
    """Locally generated process-use ID, launch token and existing-helper unit name."""

    process_use_id: str
    launch_token: str
    unit_name: str


def new_process_use_unit_identity(profile_id: str) -> ProcessUseUnitIdentity:
    """Create a 128-bit random token and bind it to a helper-generated systemd scope name."""
    token = f"p{secrets.token_hex(16)}"
    return ProcessUseUnitIdentity(
        process_use_id=f"{_PROCESS_USE_PREFIX}{token}",
        launch_token=token,
        unit_name=f"{unit_name(profile_id, token)}.scope",
    )


def build_process_use_intent_v2(
    capsule: RecoveryCapsuleV2,
    profile_id: str,
    manager_control_group_root: str,
    manager_control_group_root_identity: PhysicalIdentity,
    *,
    invocation_key: ProviderInvocationKey | None = None,
    quota_observation_id: str | None = None,
    intent_at: datetime,
    identity: ProcessUseUnitIdentity | None = None,
) -> tuple[CodexProcessUseIntentV2, ProviderProcessUseIntent]:
    """Build one typed V2 Task or quota intent from captured, capsule-bound identities."""
    if type(capsule) is not RecoveryCapsuleV2:
        raise ValueError("process-use launch requires an exact V2 recovery capsule")
    profile = next((entry for entry in capsule.profiles if entry.profile_id == profile_id), None)
    if profile is None:
        raise ValueError("process-use profile is not selected by the capsule")
    if (invocation_key is None) == (quota_observation_id is None):
        raise ValueError("exactly one Task invocation key or quota observation ID is required")
    identity = identity or new_process_use_unit_identity(profile_id)
    if identity.unit_name != f"{unit_name(profile_id, identity.launch_token)}.scope":
        raise ValueError("process-use unit identity does not match the selected profile")
    manager = CodexManagerNamespace(
        user_manager=capsule.user_manager,
        runtime_uid=capsule.runtime_uid,
        runtime_dir=capsule.runtime_dir,
        cgroup_root=capsule.cgroup_root,
    )
    common = {
        "process_use_id": identity.process_use_id,
        "runtime_id": capsule.runtime_id,
        "owner_generation": capsule.candidate_generation,
        "capsule_digest": capsule_sha256(capsule),
        "provider_id": "provider.codex",
        "profile_id": profile_id,
        "unit_name": identity.unit_name,
        "launch_token": identity.launch_token,
        "profile_root": profile.profile_root,
        "profile_lock": profile.lock,
        "manager_namespace": manager,
        "expected_executables": capsule.executables,
        "payload_version": 2,
        "resolver_version": 1,
        "unit_slice": "codex.slice",
        "manager_control_group_root": manager_control_group_root,
        "manager_control_group_root_identity": manager_control_group_root_identity,
        "unit_component": identity.unit_name,
        "expected_control_group": (
            f"{manager_control_group_root}/codex.slice/{identity.unit_name}"
        ),
    }
    if invocation_key is not None:
        intent: CodexProcessUseIntentV2 = TaskAttemptProcessUseIntentV2.model_validate(
            {**common, "purpose": "TASK_ATTEMPT", "invocation_key": invocation_key}
        )
    else:
        assert quota_observation_id is not None
        intent = QuotaObservationProcessUseIntentV2.model_validate(
            {
                **common,
                "purpose": "QUOTA_OBSERVATION",
                "quota_observation_id": quota_observation_id,
            }
        )
    payload = canonical_process_use_intent_v2_bytes(intent)
    parent = ProviderProcessUseIntent(
        process_use_id=intent.process_use_id,
        runtime_id=intent.runtime_id,
        owner_generation=intent.owner_generation,
        capsule_digest=intent.capsule_digest,
        provider_id=intent.provider_id,
        profile_id=intent.profile_id,
        unit_name=intent.unit_name,
        intent_payload=payload,
        intent_at=intent_at,
    )
    validate_process_use_intent_v2(intent, parent, capsule)
    return intent, parent


def expected_unit_description(process_use_id: str, launch_token: str, capsule_digest: str) -> str:
    """Return the exact future systemd Description value bound to this retained intent."""
    return (
        f"agent-harness-process-use={process_use_id};token={launch_token};capsule={capsule_digest}"
    )


class CodexManagerNamespace(ContractModel):
    """Capsule-bound systemd-user namespace; deliberately contains no incarnation claim."""

    user_manager: Literal["systemd-user"]
    runtime_uid: int = Field(strict=True, ge=0, le=2**31 - 1)
    runtime_dir: PhysicalIdentity
    cgroup_root: PhysicalIdentity


class _ProcessUseIntentBase(ContractModel):
    process_use_id: OpaqueId
    runtime_id: OpaqueId
    owner_generation: int = Field(strict=True, ge=1, le=2**63 - 1)
    capsule_digest: _DIGEST
    provider_id: Literal["provider.codex"]
    profile_id: OpaqueId
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    launch_token: Annotated[str, StringConstraints(strict=True, min_length=33, max_length=33)]
    profile_root: PhysicalIdentity
    profile_lock: PhysicalIdentity
    manager_namespace: CodexManagerNamespace
    expected_executables: tuple[NamedExecutable, ...] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def validate_process_token_and_unit(self) -> _ProcessUseIntentBase:
        token = self.process_use_id.removeprefix(_PROCESS_USE_PREFIX)
        if not self.process_use_id.startswith(_PROCESS_USE_PREFIX) or token != self.launch_token:
            raise ValueError("process-use ID must bind the launch token")
        if not _TOKEN_PATTERN.fullmatch(self.launch_token):
            raise ValueError("launch token must carry at least 128 random bits")
        if self.unit_name != f"{unit_name(self.profile_id, self.launch_token)}.scope":
            raise ValueError("unit name does not match the profile and process-use token")
        return self


class TaskAttemptProcessUseIntent(_ProcessUseIntentBase):
    """Typed intent for exactly one Task Attempt provider scope."""

    purpose: Literal["TASK_ATTEMPT"]
    invocation_key: ProviderInvocationKey


class QuotaObservationProcessUseIntent(_ProcessUseIntentBase):
    """Typed intent for one separately identified read-only quota observation."""

    purpose: Literal["QUOTA_OBSERVATION"]
    quota_observation_id: OpaqueId

    @model_validator(mode="after")
    def validate_quota_observation_id(self) -> QuotaObservationProcessUseIntent:
        if self.quota_observation_id == self.process_use_id:
            raise ValueError("quota observation ID must differ from process-use ID")
        return self


type CodexProcessUseIntent = Annotated[
    TaskAttemptProcessUseIntent | QuotaObservationProcessUseIntent,
    Field(discriminator="purpose"),
]
_INTENT_ADAPTER: TypeAdapter[CodexProcessUseIntent] = TypeAdapter(cast(Any, CodexProcessUseIntent))


class _ProcessUseIntentV2Base(_ProcessUseIntentBase):
    """V2 intent with an exact cgroup locator captured before any launch."""

    expected_executables: tuple[NamedExecutable | NamedBusctlExecutable, ...] = Field(
        min_length=4, max_length=5
    )  # type: ignore[assignment]
    payload_version: _VersionTwo = 2
    resolver_version: _VersionOne
    unit_slice: Literal["codex.slice"]
    manager_control_group_root: _CanonicalCgroupPathText
    manager_control_group_root_identity: PhysicalIdentity
    unit_component: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    expected_control_group: _CanonicalCgroupPathText

    @model_validator(mode="after")
    def validate_control_group_locator(self) -> _ProcessUseIntentV2Base:
        expected = f"{self.manager_control_group_root}/codex.slice/{self.unit_name}"
        if self.unit_component != self.unit_name or self.expected_control_group != expected:
            raise ValueError("process-use cgroup locator does not match its root, slice and unit")
        if (
            self.manager_control_group_root_identity.kind != "directory"
            or self.manager_control_group_root_identity.sha256 is not None
        ):
            raise ValueError("manager ControlGroup root identity must be a directory")
        return self


class TaskAttemptProcessUseIntentV2(_ProcessUseIntentV2Base):
    """Locator-bearing V2 intent for exactly one Task Attempt provider scope."""

    purpose: Literal["TASK_ATTEMPT"]
    invocation_key: ProviderInvocationKey


class QuotaObservationProcessUseIntentV2(_ProcessUseIntentV2Base):
    """Locator-bearing V2 intent for one separately identified quota observation."""

    purpose: Literal["QUOTA_OBSERVATION"]
    quota_observation_id: OpaqueId

    @model_validator(mode="after")
    def validate_quota_observation_id(self) -> QuotaObservationProcessUseIntentV2:
        if self.quota_observation_id == self.process_use_id:
            raise ValueError("quota observation ID must differ from process-use ID")
        return self


type CodexProcessUseIntentV2 = Annotated[
    TaskAttemptProcessUseIntentV2 | QuotaObservationProcessUseIntentV2,
    Field(discriminator="purpose"),
]
_INTENT_V2_ADAPTER: TypeAdapter[CodexProcessUseIntentV2] = TypeAdapter(
    cast(Any, CodexProcessUseIntentV2)
)


class CodexObservedProcessUse(ContractModel):
    """One structural systemd observation bound to the exact typed parent intent."""

    process_use_id: OpaqueId
    runtime_id: OpaqueId
    owner_generation: int = Field(strict=True, ge=1, le=2**63 - 1)
    capsule_digest: _DIGEST
    provider_id: Literal["provider.codex"]
    profile_id: OpaqueId
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    manager_namespace: CodexManagerNamespace
    unit_description: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    invocation_id: _InvocationID
    control_group: Annotated[str, StringConstraints(strict=True, min_length=2, max_length=4096)]

    @model_validator(mode="after")
    def validate_control_group_path(self) -> CodexObservedProcessUse:
        path = PurePosixPath(self.control_group)
        if (
            not path.is_absolute()
            or self.control_group == "/"
            or self.control_group.startswith("//")
            or str(path) != self.control_group
            or ".." in path.parts
            or "\x00" in self.control_group
        ):
            raise ValueError("ControlGroup must be a canonical absolute cgroup path")
        try:
            self.control_group.encode("ascii")
        except UnicodeEncodeError as error:
            raise ValueError("ControlGroup must be ASCII") from error
        return self


_OBSERVED_ADAPTER = TypeAdapter(CodexObservedProcessUse)


class CodexObservedProcessUseV2(CodexObservedProcessUse):
    """Locator-bound V2 observation; V1 observations cannot establish an empty boundary."""

    payload_version: _VersionTwo = 2
    resolver_version: _VersionOne
    unit_slice: Literal["codex.slice"]
    manager_control_group_root: _CanonicalCgroupPathText
    manager_control_group_root_identity: PhysicalIdentity
    unit_component: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    expected_control_group: _CanonicalCgroupPathText

    @model_validator(mode="after")
    def validate_observed_locator(self) -> CodexObservedProcessUseV2:
        expected = f"{self.manager_control_group_root}/codex.slice/{self.unit_name}"
        if self.unit_component != self.unit_name or self.expected_control_group != expected:
            raise ValueError("OBSERVED cgroup locator does not match its root, slice and unit")
        if self.invocation_id == "0" * 32:
            raise ValueError("OBSERVED InvocationID must be nonzero")
        if (
            self.manager_control_group_root_identity.kind != "directory"
            or self.manager_control_group_root_identity.sha256 is not None
        ):
            raise ValueError("manager ControlGroup root identity must be a directory")
        return self


_OBSERVED_V2_ADAPTER: TypeAdapter[CodexObservedProcessUseV2] = TypeAdapter(
    CodexObservedProcessUseV2
)


class NamespaceDeviceInode(ContractModel):
    """Observed device/inode identity of a namespace link."""

    device: int = Field(strict=True, ge=0, le=2**63 - 1)
    inode: int = Field(strict=True, ge=1, le=2**63 - 1)


class UnitAbsentObservation(ContractModel):
    """One exact-unit not-found result and its position in the evidence bracket."""

    status: Literal["ABSENT"]
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    load_state: Literal["not-found"]
    observed_at: AwareUtcTimestamp


class _UnitPresentStoppedBase(ContractModel):
    """Common exact, verified terminal systemd unit properties."""

    unit_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    description: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=512)]
    slice: Literal["codex.slice"]
    invocation_id: _InvocationID
    load_state: Literal["loaded"]
    active_state: Literal["inactive", "failed"]
    sub_state: Literal["dead", "failed"]
    job_id: _ExactZero
    job_path: Literal["/"]
    observed_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_unit_identity(self) -> _UnitPresentStoppedBase:
        if self.unit_id != self.unit_name:
            raise ValueError("present unit ID and name must identify the same exact unit")
        if self.invocation_id == "0" * 32:
            raise ValueError("present unit InvocationID must be nonzero")
        if (self.active_state, self.sub_state) not in {
            ("inactive", "dead"),
            ("failed", "failed"),
        }:
            raise ValueError("present unit must have an allowed terminal state and substate")
        return self


class UnitPresentStoppedObservation(_UnitPresentStoppedBase):
    """Exact terminal unit with its canonical nonempty ControlGroup property."""

    status: Literal["PRESENT_STOPPED"]
    control_group: _CanonicalCgroupPathText


class UnitPresentStoppedPrunedObservation(_UnitPresentStoppedBase):
    """Exact terminal unit whose empty cgroup was pruned by the manager."""

    status: Literal["PRESENT_STOPPED_PRUNED"]
    control_group: Literal[""]


class UnitPresentActiveObservation(ContractModel):
    """Exact active/running unit identity candidate; it grants no action authority."""

    status: Literal["PRESENT_ACTIVE"]
    unit_id: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    description: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=512)]
    slice: Literal["codex.slice"]
    invocation_id: _InvocationID
    load_state: Literal["loaded"]
    active_state: Literal["active"]
    sub_state: Literal["running"]
    job_id: _ExactZero
    job_path: Literal["/"]
    control_group: _CanonicalCgroupPathText
    observed_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_active_unit_identity(self) -> UnitPresentActiveObservation:
        if self.unit_id != self.unit_name:
            raise ValueError("active unit ID and name must identify the same exact unit")
        if self.invocation_id == "0" * 32:
            raise ValueError("active unit InvocationID must be nonzero")
        return self


type UnitObservation = Annotated[
    UnitAbsentObservation
    | UnitPresentStoppedObservation
    | UnitPresentStoppedPrunedObservation
    | UnitPresentActiveObservation,
    Field(discriminator="status"),
]
_UNIT_OBSERVATION_ADAPTER: TypeAdapter[UnitObservation] = TypeAdapter(cast(Any, UnitObservation))


def _present_unit_identity(
    observation: UnitPresentStoppedObservation | UnitPresentStoppedPrunedObservation,
) -> tuple[str, str, str, str, str, str, str, int, str, str]:
    return (
        observation.unit_id,
        observation.unit_name,
        observation.description,
        observation.slice,
        observation.invocation_id,
        observation.load_state,
        observation.active_state,
        observation.job_id,
        observation.job_path,
        observation.sub_state,
    )


def _manager_root_physical_path(capsule: RecoveryCapsule, control_group_root: str) -> str:
    return f"{capsule.cgroup_root.path.rstrip('/')}{control_group_root}"


class CgroupSubtreeAbsent(ContractModel):
    """The exact expected cgroup subtree path was absent during the filesystem check."""

    status: Literal["ABSENT"]
    control_group: _CanonicalCgroupPathText


class CgroupSubtreePopulatedEmpty(ContractModel):
    """The exact expected cgroup subtree existed and reported populated 0."""

    status: Literal["POPULATED"]
    control_group: _CanonicalCgroupPathText
    populated: _ExactZero


type CgroupSubtreeResult = Annotated[
    CgroupSubtreeAbsent | CgroupSubtreePopulatedEmpty,
    Field(discriminator="status"),
]
_SUBTREE_ADAPTER: TypeAdapter[CgroupSubtreeResult] = TypeAdapter(cast(Any, CgroupSubtreeResult))


INITIAL_CGROUP_NAMESPACE_INODE = 0xEFFFFFFB
NSFS_MAGIC = 0x6E736673
MAX_MOUNT_VIEW_ATTEMPTS = 3


class _CodexProvenEmptyBase(ContractModel):
    """Fields and equations shared by every PROVEN_EMPTY evidence version.

    This records caller-supplied observations. It neither acquires them nor proves they are fresh
    or truthful.
    """

    process_use_id: OpaqueId
    runtime_id: OpaqueId
    owner_generation: int = Field(strict=True, ge=1, le=2**63 - 1)
    capsule_digest: _DIGEST
    provider_id: Literal["provider.codex"]
    profile_id: OpaqueId
    unit_name: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    manager_namespace: CodexManagerNamespace
    intent_payload_version: _VersionTwo
    resolver_version: _VersionOne
    unit_slice: Literal["codex.slice"]
    manager_control_group_root: _CanonicalCgroupPathText
    manager_control_group_root_identity_before: PhysicalIdentity
    manager_control_group_root_identity_after: PhysicalIdentity
    unit_component: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=255)]
    expected_control_group: _CanonicalCgroupPathText
    transition: Literal["INTENT_TO_PROVEN_EMPTY", "OBSERVED_TO_PROVEN_EMPTY"]
    manager_endpoint: Literal["local-system-manager"]
    manager_user_unit_name: Annotated[
        str, StringConstraints(strict=True, min_length=1, max_length=128)
    ]
    user_service_unit_name: Annotated[
        str, StringConstraints(strict=True, min_length=1, max_length=128)
    ]
    manager_control_group: _CanonicalCgroupPathText
    user_service_control_group: _CanonicalCgroupPathText
    user_service_main_pid: int = Field(strict=True, ge=1, le=2**31 - 1)
    main_pid_before: int = Field(strict=True, ge=1, le=2**31 - 1)
    main_pid_after: int = Field(strict=True, ge=1, le=2**31 - 1)
    main_pid_start_time_before: int = Field(strict=True, ge=1, le=2**63 - 1)
    main_pid_start_time_after: int = Field(strict=True, ge=1, le=2**63 - 1)
    proc_main_pid_cgroup: _CanonicalCgroupPathText
    cgroup2_filesystem: Literal["cgroup2"]
    cgroup2_mount_root: Literal["/"]
    cgroup2_mount_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    cgroup2_mount_point_identity: PhysicalIdentity
    pinned_cgroup_root_identity: PhysicalIdentity
    unit_observation_before: UnitObservation
    filesystem_check_started_at: AwareUtcTimestamp
    filesystem_check_completed_at: AwareUtcTimestamp
    subtree_result: CgroupSubtreeResult
    unit_observation_after: UnitObservation
    previous_observed_invocation_id: _InvocationID | None = None
    previous_observed_control_group: _CanonicalCgroupPathText | None = None

    @model_validator(mode="after")
    def validate_evidence_equations(self) -> _CodexProvenEmptyBase:
        expected_service = f"user@{self.manager_namespace.runtime_uid}.service"
        expected_control_group = (
            f"{self.manager_control_group_root}/codex.slice/{self.unit_component}"
        )
        if (
            self.intent_payload_version != 2
            or self.resolver_version != 1
            or self.unit_slice != "codex.slice"
            or self.unit_component != self.unit_name
            or self.expected_control_group != expected_control_group
        ):
            raise ValueError("empty evidence has an unsupported or inconsistent locator")
        if (
            self.manager_user_unit_name != expected_service
            or self.user_service_unit_name != expected_service
            or self.manager_control_group != self.user_service_control_group
            or self.manager_control_group != self.manager_control_group_root
            or self.user_service_control_group != self.manager_control_group_root
            or self.proc_main_pid_cgroup != f"{self.user_service_control_group}/init.scope"
        ):
            raise ValueError("empty evidence user-manager ControlGroup equation is inconsistent")
        if not (
            self.user_service_main_pid == self.main_pid_before == self.main_pid_after
            and self.main_pid_start_time_before == self.main_pid_start_time_after
        ):
            raise ValueError("user-manager MainPID or process start-time identity changed")
        if (
            self.cgroup2_mount_root != "/"
            or self.cgroup2_filesystem != "cgroup2"
            or self.cgroup2_mount_point_identity != self.pinned_cgroup_root_identity
        ):
            raise ValueError("cgroup2 mount root or pinned physical identity is inconsistent")
        if (
            self.manager_control_group_root_identity_before.kind != "directory"
            or self.manager_control_group_root_identity_before.sha256 is not None
            or self.manager_control_group_root_identity_after.kind != "directory"
            or self.manager_control_group_root_identity_after.sha256 is not None
            or self.manager_control_group_root_identity_before
            != self.manager_control_group_root_identity_after
        ):
            raise ValueError("manager ControlGroup root identity changed across observations")
        if (
            self.unit_observation_before.unit_name != self.unit_name
            or self.unit_observation_after.unit_name != self.unit_name
            or self.unit_observation_before.observed_at > self.filesystem_check_started_at
            or self.filesystem_check_started_at > self.filesystem_check_completed_at
            or self.filesystem_check_completed_at > self.unit_observation_after.observed_at
        ):
            raise ValueError("exact-unit observations do not bracket the filesystem check")
        before_unit = self.unit_observation_before
        after_unit = self.unit_observation_after
        if before_unit.status == "PRESENT_ACTIVE" or after_unit.status == "PRESENT_ACTIVE":
            raise ValueError("active unit observations cannot establish PROVEN_EMPTY")
        if (
            isinstance(before_unit, UnitPresentStoppedPrunedObservation)
            or isinstance(after_unit, UnitPresentStoppedPrunedObservation)
        ) and self.subtree_result.status != "ABSENT":
            raise ValueError("pruned ControlGroup requires an independently absent subtree")
        if isinstance(before_unit, UnitAbsentObservation) and isinstance(
            after_unit, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)
        ):
            raise ValueError("exact unit cannot appear between bracket observations")
        if isinstance(
            before_unit, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)
        ) and isinstance(
            after_unit, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)
        ):
            if _present_unit_identity(before_unit) != _present_unit_identity(after_unit):
                raise ValueError("present unit identity changed across the filesystem check")
            if (
                isinstance(before_unit, UnitPresentStoppedObservation)
                and isinstance(after_unit, UnitPresentStoppedObservation)
                and before_unit.control_group != after_unit.control_group
            ):
                raise ValueError("present unit ControlGroup changed across the filesystem check")
            if isinstance(before_unit, UnitPresentStoppedPrunedObservation) and isinstance(
                after_unit, UnitPresentStoppedObservation
            ):
                raise ValueError("pruned ControlGroup cannot reappear during the bracket")
        if self.subtree_result.control_group != self.expected_control_group:
            raise ValueError("subtree result does not identify the exact expected cgroup path")
        prior_values = (
            self.previous_observed_invocation_id,
            self.previous_observed_control_group,
        )
        if (prior_values[0] is None) != (prior_values[1] is None):
            raise ValueError("previous OBSERVED identity fields must be present together")
        if (self.transition == "OBSERVED_TO_PROVEN_EMPTY") != (prior_values[0] is not None):
            raise ValueError("previous OBSERVED identity must match the PROVEN_EMPTY transition")
        return self


class CodexProvenEmptyProcessUse(_CodexProvenEmptyBase):
    """Frozen V1 PROVEN_EMPTY evidence that recorded manager namespace descriptor identities.

    V1 evidence is read-only: it can still be decoded from an existing journal event, but it is
    never constructed for a new event, converted to V2, or accepted where V2 is required.
    """

    evidence_version: _VersionOne = 1
    manager_cgroup_namespace: NamespaceDeviceInode
    observer_cgroup_namespace: NamespaceDeviceInode
    manager_mount_namespace: NamespaceDeviceInode
    observer_mount_namespace: NamespaceDeviceInode

    @model_validator(mode="after")
    def validate_v1_namespaces(self) -> CodexProvenEmptyProcessUse:
        if (
            self.manager_cgroup_namespace != self.observer_cgroup_namespace
            or self.manager_mount_namespace != self.observer_mount_namespace
        ):
            raise ValueError("manager and observer namespaces do not match")
        return self


class CodexProvenEmptyProcessUseV2(_CodexProvenEmptyBase):
    """V2 PROVEN_EMPTY evidence from the unprivileged manager-root attestation.

    It carries the Harness's own namespace identities, the user manager `init.scope` ControlGroup
    and the mount-view digest instead of any manager namespace descriptor identity.
    """

    evidence_version: _VersionTwo = 2
    attestation_version: _VersionOne = 1
    observer_cgroup_namespace: NamespaceDeviceInode
    observer_mount_namespace: NamespaceDeviceInode
    user_manager_init_scope_control_group: _CanonicalCgroupPathText
    mount_id_set_sha256: _DIGEST
    mount_count: int = Field(strict=True, ge=1, le=2**31 - 1)
    mountinfo_attempts: int = Field(strict=True, ge=1, le=MAX_MOUNT_VIEW_ATTEMPTS)
    attested_cgroup2_mount_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    manager_peer_binding: Literal["NONE"]

    @model_validator(mode="after")
    def validate_v2_attestation(self) -> CodexProvenEmptyProcessUseV2:
        if self.observer_cgroup_namespace.inode != INITIAL_CGROUP_NAMESPACE_INODE:
            raise ValueError("Harness cgroup namespace is not the initial cgroup namespace")
        if (
            self.user_manager_init_scope_control_group
            != f"{self.manager_control_group_root}/init.scope"
        ):
            raise ValueError("user-manager init.scope ControlGroup equation is inconsistent")
        if self.attested_cgroup2_mount_id != self.cgroup2_mount_id:
            raise ValueError("attested cgroup2 mount ID differs from the observed cgroup2 mount")
        return self


type CodexProvenEmptyEvidence = CodexProvenEmptyProcessUse | CodexProvenEmptyProcessUseV2
_PROVEN_EMPTY_V1_ADAPTER: TypeAdapter[CodexProvenEmptyProcessUse] = TypeAdapter(
    CodexProvenEmptyProcessUse
)
_PROVEN_EMPTY_V2_ADAPTER: TypeAdapter[CodexProvenEmptyProcessUseV2] = TypeAdapter(
    CodexProvenEmptyProcessUseV2
)


def _proven_empty_adapter(
    evidence: CodexProvenEmptyEvidence,
) -> TypeAdapter[Any]:
    if type(evidence) is CodexProvenEmptyProcessUse:
        return _PROVEN_EMPTY_V1_ADAPTER
    if type(evidence) is CodexProvenEmptyProcessUseV2:
        return _PROVEN_EMPTY_V2_ADAPTER
    raise TypeError("evidence must be exactly a V1 or V2 PROVEN_EMPTY model")


def _decode_proven_empty_evidence(decoded: object) -> CodexProvenEmptyEvidence:
    """Select the evidence model by its exact integer version; never coerce between versions."""
    if not isinstance(decoded, dict):
        raise ValueError("PROVEN_EMPTY evidence must be a JSON object")
    version = decoded.get("evidence_version")
    if type(version) is int and version == 1:
        return _PROVEN_EMPTY_V1_ADAPTER.validate_python(decoded)
    if type(version) is int and version == 2:
        return _PROVEN_EMPTY_V2_ADAPTER.validate_python(decoded)
    raise ValueError("PROVEN_EMPTY evidence version is unsupported")


def _copied_model_data(value: object, active: set[int] | None = None) -> object:
    """Copy model state recursively, retaining copied extras for strict revalidation."""
    if active is None:
        active = set()
    if isinstance(value, BaseModel):
        identity = id(value)
        if identity in active:
            raise ValueError("copied process-use model contains a cycle")
        active.add(identity)
        fields = type(value).model_fields
        extras = set(value.__dict__) - fields.keys()
        model_extras = getattr(value, "__pydantic_extra__", None)
        if extras or model_extras:
            active.remove(identity)
            raise ValueError("copied process-use model contains extra fields")
        result = {name: _copied_model_data(getattr(value, name), active) for name in fields}
        active.remove(identity)
        return result
    if isinstance(value, tuple):
        return tuple(_copied_model_data(item, active) for item in value)
    if isinstance(value, list):
        return [_copied_model_data(item, active) for item in value]
    if isinstance(value, dict):
        return {
            _copied_model_data(key, active): _copied_model_data(item, active)
            for key, item in value.items()
        }
    return value


def _validate_capsule(capsule: RecoveryCapsule) -> RecoveryCapsule:
    if type(capsule) not in (RecoveryCapsule, RecoveryCapsuleV2):
        raise TypeError("capsule must be a RecoveryCapsule")
    try:
        model = RecoveryCapsuleV2 if type(capsule) is RecoveryCapsuleV2 else RecoveryCapsule
        return model.model_validate(_copied_model_data(capsule))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("recovery capsule is invalid") from error


def _validate_parent(parent: ProviderProcessUseIntent) -> ProviderProcessUseIntent:
    if not isinstance(parent, ProviderProcessUseIntent):
        raise TypeError("parent must be a ProviderProcessUseIntent")
    try:
        return ProviderProcessUseIntent.model_validate(_copied_model_data(parent))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("generic process-use parent is invalid") from error


def _validate_typed_intent(
    intent: CodexProcessUseIntent,
) -> CodexProcessUseIntent:
    if not isinstance(intent, (TaskAttemptProcessUseIntent, QuotaObservationProcessUseIntent)):
        raise TypeError("intent must be a typed Codex process-use intent")
    try:
        return _INTENT_ADAPTER.validate_python(_copied_model_data(intent))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("typed Codex process-use intent is invalid") from error


def _validate_typed_intent_v2(
    intent: CodexProcessUseIntentV2,
) -> CodexProcessUseIntentV2:
    if not isinstance(intent, (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2)):
        raise TypeError("intent must be a locator-bearing V2 Codex process-use intent")
    try:
        return _INTENT_V2_ADAPTER.validate_python(_copied_model_data(intent))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("typed Codex process-use V2 intent is invalid") from error


def _bind_intent_to_parent_capsule(
    checked_intent: _ProcessUseIntentBase,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> tuple[ProviderProcessUseIntent, RecoveryCapsule]:
    checked_parent = _validate_parent(parent)
    checked_capsule = _validate_capsule(capsule)
    expected = (
        checked_parent.process_use_id,
        checked_parent.runtime_id,
        checked_parent.owner_generation,
        checked_parent.capsule_digest,
        checked_parent.provider_id,
        checked_parent.profile_id,
        checked_parent.unit_name,
    )
    actual = (
        checked_intent.process_use_id,
        checked_intent.runtime_id,
        checked_intent.owner_generation,
        checked_intent.capsule_digest,
        checked_intent.provider_id,
        checked_intent.profile_id,
        checked_intent.unit_name,
    )
    if actual != expected:
        raise ValueError("typed process-use intent does not match its generic parent")
    if (
        checked_capsule.runtime_id != checked_intent.runtime_id
        or checked_capsule.candidate_generation != checked_intent.owner_generation
        or capsule_sha256(checked_capsule) != checked_intent.capsule_digest
    ):
        raise ValueError("typed process-use intent does not match its recovery capsule")
    profile = next(
        (item for item in checked_capsule.profiles if item.profile_id == checked_intent.profile_id),
        None,
    )
    if profile is None:
        raise ValueError("process-use profile is not selected by the capsule")
    manager = CodexManagerNamespace(
        user_manager=checked_capsule.user_manager,
        runtime_uid=checked_capsule.runtime_uid,
        runtime_dir=checked_capsule.runtime_dir,
        cgroup_root=checked_capsule.cgroup_root,
    )
    if (
        checked_intent.profile_root != profile.profile_root
        or checked_intent.profile_lock != profile.lock
        or checked_intent.manager_namespace != manager
        or checked_intent.expected_executables != checked_capsule.executables
    ):
        raise ValueError("typed process-use intent identity differs from its capsule")
    if (
        isinstance(checked_intent, (TaskAttemptProcessUseIntent, TaskAttemptProcessUseIntentV2))
        and (
            checked_intent.invocation_key.scope.project_id,
            checked_intent.profile_id,
        )
        not in checked_capsule.project_profiles
    ):
        raise ValueError("Task Project/profile pair is not selected by the capsule")
    if checked_parent.intent_payload != _encode_model(checked_intent):
        raise ValueError("typed process-use intent bytes differ from the generic parent payload")
    return checked_parent, checked_capsule


def validate_unbound_process_use_intent_v1(
    intent: CodexProcessUseIntent,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntent:
    """Validate a locator-free V1 payload for audit only; this grants no empty-proof binding."""
    checked_intent = _validate_typed_intent(intent)
    _bind_intent_to_parent_capsule(checked_intent, parent, capsule)
    return checked_intent


def validate_process_use_intent_v2(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntentV2:
    """Revalidate and bind a locator-bearing V2 intent without upgrading V1 records."""
    checked_intent = _validate_typed_intent_v2(intent)
    _bind_intent_to_parent_capsule(checked_intent, parent, capsule)
    checked_capsule = _validate_capsule(capsule)
    if (
        checked_intent.payload_version != 2
        or checked_intent.resolver_version != 1
        or checked_intent.unit_slice != "codex.slice"
        or checked_intent.unit_component != checked_intent.unit_name
        or checked_intent.expected_control_group
        != f"{checked_intent.manager_control_group_root}/codex.slice/{checked_intent.unit_name}"
        or checked_intent.manager_control_group_root_identity.path
        != _manager_root_physical_path(checked_capsule, checked_intent.manager_control_group_root)
        or checked_intent.manager_control_group_root_identity.device
        != checked_capsule.cgroup_root.device
    ):
        raise ValueError("process-use V2 locator or manager-root identity is unsupported")
    return checked_intent


def validate_process_use_intent(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntentV2:
    """Authority-facing intent validator; requires the V2 expected-ControlGroup locator."""
    return validate_process_use_intent_v2(intent, parent, capsule)


def _encode_model(model: ContractModel) -> bytes:
    try:
        encoded = json.dumps(
            model.model_dump(mode="json"),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("ascii")
    except (RecursionError, TypeError, ValueError) as error:
        raise ValueError("process-use payload cannot be encoded canonically") from error
    if not 1 <= len(encoded) <= MAX_PROCESS_USE_PAYLOAD_BYTES:
        raise ValueError("process-use payload exceeds the supported size")
    return encoded


def _decode_json_object(payload: bytes) -> object:
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_PROCESS_USE_PAYLOAD_BYTES:
        raise ValueError("process-use payload is missing or exceeds the supported size")

    def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("process-use JSON contains a duplicate key")
            result[key] = value
        return result

    def reject_constant(value: str) -> object:
        raise ValueError(f"invalid JSON constant: {value}")

    try:
        decoded = json.loads(
            payload.decode("ascii"),
            object_pairs_hook=unique_pairs,
            parse_constant=reject_constant,
        )
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
        TypeError,
        ValueError,
    ) as error:
        raise ValueError("process-use payload is malformed or non-ASCII") from error
    if not isinstance(decoded, dict):
        raise ValueError("process-use payload root must be an object")
    return decoded


def encode_process_use_intent(
    intent: CodexProcessUseIntent,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> bytes:
    """Validate copied models and encode one canonical typed intent."""
    checked = validate_unbound_process_use_intent_v1(intent, parent, capsule)
    return _encode_model(checked)


def canonical_process_use_intent_bytes(intent: CodexProcessUseIntent) -> bytes:
    """Encode a validated typed intent before constructing its generic parent envelope."""
    return _encode_model(_validate_typed_intent(intent))


def decode_process_use_intent(
    payload: bytes,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntent:
    """Decode canonical strict intent bytes and validate all parent/capsule bindings."""
    decoded = _decode_json_object(payload)
    try:
        intent = _INTENT_ADAPTER.validate_python(decoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("process-use intent payload is invalid") from error
    if _encode_model(intent) != payload:
        raise ValueError("process-use intent payload is not canonical")
    return validate_unbound_process_use_intent_v1(intent, parent, capsule)


def canonical_process_use_intent_v2_bytes(intent: CodexProcessUseIntentV2) -> bytes:
    """Encode a validated locator-bearing intent before constructing its generic parent."""
    return _encode_model(_validate_typed_intent_v2(intent))


def encode_process_use_intent_v2(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> bytes:
    """Validate and encode the exact V2 locator bound to the generic parent and capsule."""
    return _encode_model(validate_process_use_intent_v2(intent, parent, capsule))


def decode_process_use_intent_v2(
    payload: bytes,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntentV2:
    """Decode only locator-bearing V2 intents and validate all parent/capsule bindings."""
    decoded = _decode_json_object(payload)
    try:
        intent = _INTENT_V2_ADAPTER.validate_python(decoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("process-use V2 intent payload is invalid") from error
    if _encode_model(intent) != payload:
        raise ValueError("process-use V2 intent payload is not canonical")
    return validate_process_use_intent_v2(intent, parent, capsule)


def validate_observed_process_use(
    observation: CodexObservedProcessUse,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUse:
    """Bind one retained OBSERVED event to its exact intent, parent and capsule."""
    checked_intent = validate_unbound_process_use_intent_v1(intent, parent, capsule)
    checked_parent = _validate_parent(parent)
    checked_capsule = _validate_capsule(capsule)
    if not isinstance(observation, CodexObservedProcessUse):
        raise TypeError("observation must be a CodexObservedProcessUse")
    try:
        checked_observation = _OBSERVED_ADAPTER.validate_python(_copied_model_data(observation))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("typed Codex OBSERVED payload is invalid") from error
    expected_manager = CodexManagerNamespace(
        user_manager=checked_capsule.user_manager,
        runtime_uid=checked_capsule.runtime_uid,
        runtime_dir=checked_capsule.runtime_dir,
        cgroup_root=checked_capsule.cgroup_root,
    )
    if (
        checked_observation.process_use_id != checked_parent.process_use_id
        or checked_observation.runtime_id != checked_parent.runtime_id
        or checked_observation.owner_generation != checked_parent.owner_generation
        or checked_observation.capsule_digest != checked_parent.capsule_digest
        or checked_observation.provider_id != checked_parent.provider_id
        or checked_observation.profile_id != checked_parent.profile_id
        or checked_observation.unit_name != checked_parent.unit_name
        or checked_observation.manager_namespace != expected_manager
        or checked_observation.unit_description
        != expected_unit_description(
            checked_intent.process_use_id,
            checked_intent.launch_token,
            checked_intent.capsule_digest,
        )
    ):
        raise ValueError("OBSERVED payload does not match its intent or manager namespace")
    return checked_observation


def encode_observed_process_use(
    observation: CodexObservedProcessUse,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntent,
    capsule: RecoveryCapsule,
) -> bytes:
    """Validate copied observation and parent models before canonical encoding."""
    return _encode_model(validate_observed_process_use(observation, parent, intent, capsule))


def decode_observed_process_use(
    payload: bytes,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUse:
    """Decode canonical strict OBSERVED bytes and validate their capsule binding."""
    decoded = _decode_json_object(payload)
    try:
        observation = _OBSERVED_ADAPTER.validate_python(decoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("OBSERVED payload is invalid") from error
    if _encode_model(observation) != payload:
        raise ValueError("OBSERVED payload is not canonical")
    return validate_observed_process_use(observation, parent, intent, capsule)


def validate_observed_process_use_v2(
    observation: CodexObservedProcessUseV2,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUseV2:
    """Bind a locator-bearing V2 OBSERVED record to its exact V2 intent and capsule."""
    checked_intent = validate_process_use_intent_v2(intent, parent, capsule)
    checked_parent = _validate_parent(parent)
    checked_capsule = _validate_capsule(capsule)
    if not isinstance(observation, CodexObservedProcessUseV2):
        raise TypeError("observation must be a locator-bearing CodexObservedProcessUseV2")
    try:
        checked_observation = _OBSERVED_V2_ADAPTER.validate_python(_copied_model_data(observation))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("typed Codex OBSERVED V2 payload is invalid") from error
    expected_manager = CodexManagerNamespace(
        user_manager=checked_capsule.user_manager,
        runtime_uid=checked_capsule.runtime_uid,
        runtime_dir=checked_capsule.runtime_dir,
        cgroup_root=checked_capsule.cgroup_root,
    )
    expected_locator = (
        checked_intent.resolver_version,
        checked_intent.unit_slice,
        checked_intent.manager_control_group_root,
        checked_intent.manager_control_group_root_identity,
        checked_intent.unit_component,
        checked_intent.expected_control_group,
    )
    actual_locator = (
        checked_observation.resolver_version,
        checked_observation.unit_slice,
        checked_observation.manager_control_group_root,
        checked_observation.manager_control_group_root_identity,
        checked_observation.unit_component,
        checked_observation.expected_control_group,
    )
    if (
        checked_observation.process_use_id != checked_parent.process_use_id
        or checked_observation.runtime_id != checked_parent.runtime_id
        or checked_observation.owner_generation != checked_parent.owner_generation
        or checked_observation.capsule_digest != checked_parent.capsule_digest
        or checked_observation.provider_id != checked_parent.provider_id
        or checked_observation.profile_id != checked_parent.profile_id
        or checked_observation.unit_name != checked_parent.unit_name
        or checked_observation.manager_namespace != expected_manager
        or checked_observation.unit_description
        != expected_unit_description(
            checked_intent.process_use_id,
            checked_intent.launch_token,
            checked_intent.capsule_digest,
        )
        or actual_locator != expected_locator
        or checked_observation.control_group != checked_intent.expected_control_group
    ):
        raise ValueError("OBSERVED V2 payload does not match its parent or cgroup locator")
    return checked_observation


def encode_observed_process_use_v2(
    observation: CodexObservedProcessUseV2,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
) -> bytes:
    """Validate copied V2 observation and exact locator before canonical encoding."""
    return _encode_model(validate_observed_process_use_v2(observation, parent, intent, capsule))


def decode_observed_process_use_v2(
    payload: bytes,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUseV2:
    """Decode canonical locator-bearing V2 OBSERVED evidence and validate all bindings."""
    decoded = _decode_json_object(payload)
    try:
        observation = _OBSERVED_V2_ADAPTER.validate_python(decoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("OBSERVED V2 payload is invalid") from error
    if _encode_model(observation) != payload:
        raise ValueError("OBSERVED V2 payload is not canonical")
    return validate_observed_process_use_v2(observation, parent, intent, capsule)


def validate_proven_empty_process_use(
    evidence: CodexProvenEmptyEvidence,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
    previous_observed: CodexObservedProcessUseV2 | None,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> CodexProvenEmptyEvidence:
    """Validate structural empty-boundary evidence against a V2 locator and capsule.

    Both frozen V1 evidence (read only) and V2 evidence validate here, each against its own model;
    the version is never coerced. This function validates field consistency only. It does not
    inspect the operating system or establish freshness, containment, process absence, or recovery
    authority.
    """
    checked_intent = validate_process_use_intent_v2(intent, parent, capsule)
    checked_parent = _validate_parent(parent)
    checked_capsule = _validate_capsule(capsule)
    adapter = _proven_empty_adapter(evidence)
    if isinstance(evidence.unit_observation_before, UnitPresentActiveObservation) or isinstance(
        evidence.unit_observation_after, UnitPresentActiveObservation
    ):
        raise ValueError("active unit observations cannot establish PROVEN_EMPTY")
    try:
        checked_evidence = cast(
            CodexProvenEmptyEvidence, adapter.validate_python(_copied_model_data(evidence))
        )
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("typed Codex PROVEN_EMPTY payload is invalid") from error
    if (
        checked_evidence.process_use_id != checked_parent.process_use_id
        or checked_evidence.runtime_id != checked_parent.runtime_id
        or checked_evidence.owner_generation != checked_parent.owner_generation
        or checked_evidence.capsule_digest != checked_parent.capsule_digest
        or checked_evidence.provider_id != checked_parent.provider_id
        or checked_evidence.profile_id != checked_parent.profile_id
        or checked_evidence.unit_name != checked_parent.unit_name
    ):
        raise ValueError("PROVEN_EMPTY payload does not match its generic parent")
    if (
        checked_evidence.manager_namespace
        != CodexManagerNamespace(
            user_manager=checked_capsule.user_manager,
            runtime_uid=checked_capsule.runtime_uid,
            runtime_dir=checked_capsule.runtime_dir,
            cgroup_root=checked_capsule.cgroup_root,
        )
        or checked_evidence.intent_payload_version != checked_intent.payload_version
        or checked_evidence.resolver_version != checked_intent.resolver_version
        or checked_evidence.unit_slice != checked_intent.unit_slice
        or checked_evidence.manager_control_group_root != checked_intent.manager_control_group_root
        or attest_manager_root_identity(
            checked_evidence.manager_control_group_root_identity_before,
            checked_intent.manager_control_group_root_identity,
            stored_boot_id=stored_boot_id,
            current_boot_id=current_boot_id,
        )
        != checked_evidence.manager_control_group_root_identity_before
        or attest_manager_root_identity(
            checked_evidence.manager_control_group_root_identity_after,
            checked_intent.manager_control_group_root_identity,
            stored_boot_id=stored_boot_id,
            current_boot_id=current_boot_id,
        )
        != checked_evidence.manager_control_group_root_identity_after
        or checked_intent.manager_control_group_root_identity.path
        != _manager_root_physical_path(checked_capsule, checked_intent.manager_control_group_root)
        or checked_evidence.unit_component != checked_intent.unit_component
        or checked_evidence.expected_control_group != checked_intent.expected_control_group
        or checked_evidence.cgroup2_mount_point_identity != checked_capsule.cgroup_root
        or checked_evidence.pinned_cgroup_root_identity != checked_capsule.cgroup_root
    ):
        raise ValueError("PROVEN_EMPTY payload differs from its intent locator or capsule")
    prior_values = (
        checked_evidence.previous_observed_invocation_id,
        checked_evidence.previous_observed_control_group,
    )
    present_units = tuple(
        observation
        for observation in (
            checked_evidence.unit_observation_before,
            checked_evidence.unit_observation_after,
        )
        if isinstance(
            observation,
            (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation),
        )
    )
    expected_description = expected_unit_description(
        checked_intent.process_use_id,
        checked_intent.launch_token,
        checked_intent.capsule_digest,
    )
    for present_unit in present_units:
        if (
            present_unit.unit_id != checked_intent.unit_name
            or present_unit.unit_name != checked_intent.unit_name
            or present_unit.description != expected_description
            or present_unit.slice != checked_intent.unit_slice
            or (
                isinstance(present_unit, UnitPresentStoppedObservation)
                and present_unit.control_group != checked_intent.expected_control_group
            )
            or (
                isinstance(present_unit, UnitPresentStoppedPrunedObservation)
                and checked_evidence.subtree_result.status != "ABSENT"
            )
        ):
            raise ValueError("present unit identity differs from the retained intent")
    if previous_observed is None:
        if checked_evidence.transition != "INTENT_TO_PROVEN_EMPTY" or prior_values != (None, None):
            raise ValueError("direct PROVEN_EMPTY transition does not match journal history")
    else:
        if checked_evidence.transition != "OBSERVED_TO_PROVEN_EMPTY":
            raise ValueError("PROVEN_EMPTY transition does not match previous OBSERVED evidence")
        checked_observed = validate_observed_process_use_v2(
            previous_observed, checked_parent, checked_intent, checked_capsule
        )
        if prior_values != (
            checked_observed.invocation_id,
            checked_observed.control_group,
        ):
            raise ValueError("PROVEN_EMPTY does not match the retained OBSERVED identity")
        if any(
            present_unit.invocation_id != checked_observed.invocation_id
            or (
                isinstance(present_unit, UnitPresentStoppedObservation)
                and present_unit.control_group != checked_observed.control_group
            )
            for present_unit in present_units
        ):
            raise ValueError("present unit differs from the retained OBSERVED identity")
    return checked_evidence


def encode_proven_empty_process_use(
    evidence: CodexProvenEmptyProcessUseV2,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
    previous_observed: CodexObservedProcessUseV2 | None,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> bytes:
    """Validate copied V2 evidence and encode its canonical structural record.

    Frozen V1 evidence is never encoded for a new event.
    """
    if type(evidence) is not CodexProvenEmptyProcessUseV2:
        raise TypeError("new PROVEN_EMPTY evidence must be exactly CodexProvenEmptyProcessUseV2")
    return _encode_model(
        validate_proven_empty_process_use(
            evidence,
            parent,
            intent,
            capsule,
            previous_observed,
            stored_boot_id=stored_boot_id,
            current_boot_id=current_boot_id,
        )
    )


def decode_proven_empty_process_use(
    payload: bytes,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsule,
    previous_observed: CodexObservedProcessUseV2 | None,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> CodexProvenEmptyEvidence:
    """Decode canonical structural empty-boundary evidence and validate every binding.

    The exact integer `evidence_version` selects the V1 or V2 model; a V1 payload is never
    accepted as V2 or the reverse.
    """
    decoded = _decode_json_object(payload)
    try:
        evidence = _decode_proven_empty_evidence(decoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("PROVEN_EMPTY payload is invalid") from error
    if _encode_model(evidence) != payload:
        raise ValueError("PROVEN_EMPTY payload is not canonical")
    return validate_proven_empty_process_use(
        evidence,
        parent,
        intent,
        capsule,
        previous_observed,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )


def observed_event_input(
    observation: CodexObservedProcessUse,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntent,
    capsule: RecoveryCapsule,
    recorded_at: datetime,
) -> ProviderProcessUseEventInput:
    """Validate typed evidence before constructing generic OBSERVED event input."""
    payload = encode_observed_process_use(observation, parent, intent, capsule)
    return ProviderProcessUseEventInput(
        process_use_id=observation.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=payload,
        recorded_at=recorded_at,
    )


def proven_empty_event_input(
    record: ProviderProcessUseRecord,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsuleV2,
    evidence: CodexProvenEmptyProcessUseV2,
    recorded_at: datetime,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> ProviderProcessUseEventInput:
    """Prepare a validated next PROVEN_EMPTY journal event without appending it.

    Only V2 evidence can be written. Retained V1 events are read as terminal history for their own
    record and make this function refuse as terminal.
    """
    if type(evidence) is not CodexProvenEmptyProcessUseV2:
        raise TypeError("new PROVEN_EMPTY evidence must be exactly CodexProvenEmptyProcessUseV2")
    if not isinstance(record, ProviderProcessUseRecord):
        raise TypeError("record must be a ProviderProcessUseRecord")
    if type(capsule) is not RecoveryCapsuleV2:
        raise TypeError("PROVEN_EMPTY event preparation requires RecoveryCapsuleV2")
    try:
        checked_record = ProviderProcessUseRecord.model_validate(_copied_model_data(record))
    except (ValidationError, TypeError, ValueError) as error:
        raise ValueError("process-use record is invalid") from error
    checked_parent = _validate_parent(parent)
    checked_capsule = _validate_capsule(capsule)
    if checked_record.intent != checked_parent:
        raise ValueError("process-use record intent differs from the exact generic parent")
    if (
        checked_record.intent_digest
        != hashlib.sha256(checked_record.intent.intent_payload).hexdigest()
    ):
        raise ValueError("process-use intent digest does not match its payload")
    decoded_intent = decode_process_use_intent_v2(
        checked_record.intent.intent_payload,
        checked_parent,
        checked_capsule,
    )
    checked_intent = validate_process_use_intent_v2(intent, checked_parent, checked_capsule)
    if decoded_intent != checked_intent:
        raise ValueError("recorded process-use intent differs from the supplied V2 intent")

    previous_observed: CodexObservedProcessUseV2 | None = None
    previous_recorded_at = checked_record.intent.intent_at
    for stored_event in checked_record.events:
        if stored_event.recorded_at < previous_recorded_at:
            raise ValueError("process-use event timestamps are not chronological")
        if stored_event.event_digest != hashlib.sha256(stored_event.event_payload).hexdigest():
            raise ValueError("process-use event digest does not match its payload")
        if stored_event.event_kind == "OBSERVED":
            previous_observed = decode_observed_process_use_v2(
                stored_event.event_payload,
                checked_parent,
                checked_intent,
                checked_capsule,
            )
        else:
            stored_evidence = decode_proven_empty_process_use(
                stored_event.event_payload,
                checked_parent,
                checked_intent,
                checked_capsule,
                previous_observed,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
            latest_fact_at = max(
                stored_evidence.unit_observation_after.observed_at,
                stored_evidence.filesystem_check_completed_at,
            )
            if stored_event.recorded_at < latest_fact_at:
                raise ValueError("PROVEN_EMPTY event was recorded before its evidence")
        previous_recorded_at = stored_event.recorded_at

    if not checked_record.events:
        previous_observed = None
        sequence = 1
    elif len(checked_record.events) == 1 and checked_record.events[0].event_kind == "OBSERVED":
        if previous_observed is None:
            raise ValueError("process-use OBSERVED history is unsupported")
        sequence = 2
    else:
        raise ValueError("process-use history is terminal or unsupported")

    payload = encode_proven_empty_process_use(
        evidence,
        checked_parent,
        checked_intent,
        checked_capsule,
        previous_observed,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )
    event_input = ProviderProcessUseEventInput(
        process_use_id=checked_record.intent.process_use_id,
        sequence=sequence,
        event_kind="PROVEN_EMPTY",
        event_payload=payload,
        recorded_at=recorded_at,
    )
    checked_evidence = decode_proven_empty_process_use(
        payload,
        checked_parent,
        checked_intent,
        checked_capsule,
        previous_observed,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )
    latest_fact_at = max(
        checked_evidence.unit_observation_after.observed_at,
        checked_evidence.filesystem_check_completed_at,
    )
    if event_input.recorded_at < checked_record.intent.intent_at:
        raise ValueError("PROVEN_EMPTY event precedes its process-use intent")
    if checked_record.events and event_input.recorded_at < checked_record.events[-1].recorded_at:
        raise ValueError("PROVEN_EMPTY event timestamp precedes its retained predecessor")
    if event_input.recorded_at < latest_fact_at:
        raise ValueError("PROVEN_EMPTY event was recorded before its evidence")
    return event_input
