"""Strict offline Codex process-use intent and observation payload contracts."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, cast

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from agent_harness.contracts.common import ContractModel, OpaqueId
from agent_harness.providers.codex.launch import unit_name
from agent_harness.providers.codex.recovery_capsule import (
    MAX_RECOVERY_CAPSULE_BYTES,
    NamedExecutable,
    PhysicalIdentity,
    RecoveryCapsule,
    capsule_sha256,
)
from agent_harness.state.invocations import (
    ProviderInvocationKey,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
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
    if not isinstance(capsule, RecoveryCapsule):
        raise TypeError("capsule must be a RecoveryCapsule")
    try:
        return RecoveryCapsule.model_validate(_copied_model_data(capsule))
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


def validate_process_use_intent(
    intent: CodexProcessUseIntent,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexProcessUseIntent:
    """Revalidate and bind typed intent, generic envelope, and capsule identities exactly."""
    checked_intent = _validate_typed_intent(intent)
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
    expected_executables = checked_capsule.executables
    if (
        checked_intent.profile_root != profile.profile_root
        or checked_intent.profile_lock != profile.lock
        or checked_intent.manager_namespace != manager
        or checked_intent.expected_executables != expected_executables
    ):
        raise ValueError("typed process-use intent identity differs from its capsule")
    if (
        isinstance(checked_intent, TaskAttemptProcessUseIntent)
        and (
            checked_intent.invocation_key.scope.project_id,
            checked_intent.profile_id,
        )
        not in checked_capsule.project_profiles
    ):
        raise ValueError("Task Project/profile pair is not selected by the capsule")
    if checked_parent.intent_payload != _encode_model(checked_intent):
        raise ValueError("typed process-use intent bytes differ from the generic parent payload")
    return checked_intent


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
    checked = validate_process_use_intent(intent, parent, capsule)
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
    return validate_process_use_intent(intent, parent, capsule)


def validate_observed_process_use(
    observation: CodexObservedProcessUse,
    parent: ProviderProcessUseIntent,
    intent: CodexProcessUseIntent,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUse:
    """Bind one retained OBSERVED event to its exact intent, parent and capsule."""
    checked_intent = validate_process_use_intent(intent, parent, capsule)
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
