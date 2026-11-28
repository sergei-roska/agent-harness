"""Provider-neutral capability and execution exchange data contracts."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import (
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    InstructionText,
    NonBlankText,
    OpaqueId,
)
from agent_harness.contracts.configuration import ConfigurationSnapshot
from agent_harness.contracts.execution import ArtifactReference, AttemptRecord, RunScope

ProviderText = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=512)]
PositiveTimeoutSeconds = Annotated[int, Field(strict=True, ge=1, le=86400)]
CapabilityStatus = Literal["SUPPORTED", "UNSUPPORTED", "UNKNOWN"]
CapabilityId = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=96,
        pattern=r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$",
    ),
]


class ProviderIdentity(ContractModel):
    """Pinned provider and adapter identity; native IDs remain opaque text."""

    provider_id: OpaqueId
    adapter_id: OpaqueId
    adapter_version: NonBlankText
    provider_version: NonBlankText | None = None


class CapabilityEvidence(ContractModel):
    """Provenance for a capability claim, not proof of enforcement."""

    source: Literal["TEST", "DOCUMENTATION", "OBSERVATION"]
    reference: NonBlankText
    observed_at: AwareUtcTimestamp
    test_only: Annotated[bool, Field(strict=True)] = False


class CapabilityDeclaration(ContractModel):
    """Extensible provider capability state and optional supporting evidence."""

    capability_id: CapabilityId
    status: CapabilityStatus
    evidence: CapabilityEvidence | None = None

    @model_validator(mode="after")
    def validate_evidence(self) -> CapabilityDeclaration:
        if self.status == "SUPPORTED" and self.evidence is None:
            raise ValueError("supported capabilities require evidence")
        if (
            self.evidence is not None
            and self.evidence.source == "TEST"
            and not self.evidence.test_only
        ):
            raise ValueError("test evidence must be labeled test_only")
        return self


class CapabilitySet(ContractModel):
    """Capability declarations for one pinned provider/adapter pair."""

    provider: ProviderIdentity
    capabilities: tuple[CapabilityDeclaration, ...] = ()

    @model_validator(mode="after")
    def validate_unique_capabilities(self) -> CapabilitySet:
        ids = tuple(item.capability_id for item in self.capabilities)
        if len(ids) != len(set(ids)):
            raise ValueError("capability IDs must be unique")
        return self

    def require_supported(self, capability_ids: tuple[CapabilityId, ...]) -> None:
        by_id = {item.capability_id: item.status for item in self.capabilities}
        missing = [item for item in capability_ids if by_id.get(item) != "SUPPORTED"]
        if missing:
            raise ValueError(f"required capabilities are not supported: {', '.join(missing)}")


class ProviderExecutionRequest(ContractModel):
    """Explicit bounded provider input pinned to snapshot and attempt lineage."""

    request_id: OpaqueId
    snapshot_id: OpaqueId
    scope: RunScope
    step_id: OpaqueId
    attempt_id: OpaqueId
    agent_id: OpaqueId
    profile_id: OpaqueId
    provider: ProviderIdentity
    instructions: InstructionText
    workspace_ref: NonBlankText
    model_selection: ProviderText | None = None
    timeout_seconds: PositiveTimeoutSeconds
    required_capability_ids: tuple[CapabilityId, ...] = ()

    @model_validator(mode="after")
    def validate_required_unique(self) -> ProviderExecutionRequest:
        if len(set(self.required_capability_ids)) != len(self.required_capability_ids):
            raise ValueError("required capability IDs must be unique")
        return self


def validate_request_lineage(
    request: ProviderExecutionRequest,
    snapshot: ConfigurationSnapshot,
    attempt: AttemptRecord,
) -> None:
    """Validate provider request references against the existing snapshot and attempt."""
    if request.snapshot_id != snapshot.snapshot_id:
        raise ValueError("request snapshot_id does not match ConfigurationSnapshot")
    if request.scope.project_id != snapshot.project.project_id:
        raise ValueError("request project scope does not match ConfigurationSnapshot")
    if request.scope != attempt.scope:
        raise ValueError("request scope does not match AttemptRecord")
    if request.attempt_id != attempt.attempt_id or request.step_id != attempt.step_id:
        raise ValueError("request Step/Attempt lineage does not match AttemptRecord")
    if (request.agent_id, request.profile_id, request.provider.provider_id) != (
        attempt.agent_id,
        attempt.profile_id,
        attempt.provider_id,
    ):
        raise ValueError("request Agent/Profile/provider does not match AttemptRecord")
    agents = {agent.agent_id: agent for agent in snapshot.agents}
    profiles = {profile.profile_id: profile for profile in snapshot.profiles}
    agent = agents.get(request.agent_id)
    profile = profiles.get(request.profile_id)
    if agent is None or profile is None:
        raise ValueError("request Agent and Profile must resolve in ConfigurationSnapshot")
    if agent.profile_id != request.profile_id or agent.provider_id != request.provider.provider_id:
        raise ValueError("request provider/Profile does not match pinned Agent")
    if profile.provider_id != request.provider.provider_id:
        raise ValueError("request provider does not match pinned Profile")
    if request.workspace_ref != snapshot.project.workspace_ref:
        raise ValueError("request workspace_ref does not match pinned Project")


def validate_request_capabilities(
    request: ProviderExecutionRequest, capabilities: CapabilitySet
) -> None:
    """Reject absent, unknown, or unsupported requirements for the pinned provider."""
    if request.provider != capabilities.provider:
        raise ValueError("capability set provider identity does not match request")
    capabilities.require_supported(request.required_capability_ids)


class ProviderProgressPayload(ContractModel):
    """Nonterminal progress text; it does not establish Task completion."""

    kind: Literal["PROGRESS"] = "PROGRESS"
    message: NonBlankText


class ProviderTerminalPayload(ContractModel):
    """Terminal event marker with no Task acceptance implication."""

    kind: Literal["TERMINAL"] = "TERMINAL"
    outcome: Literal["SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]


ProviderEventPayload = Annotated[
    ProviderProgressPayload | ProviderTerminalPayload,
    Field(discriminator="kind"),
]


class ProviderEvent(ContractModel):
    """Strictly correlated provider event with a monotonic sequence number."""

    request_id: OpaqueId
    scope: RunScope
    attempt_id: OpaqueId
    sequence: Annotated[int, Field(strict=True, ge=0)]
    occurred_at: AwareUtcTimestamp
    payload: ProviderEventPayload


ProviderErrorKind = Literal[
    "AUTHENTICATION",
    "VERIFIED_QUOTA",
    "TRANSIENT_FAILURE",
    "TIMEOUT",
    "CANCELLATION",
    "UNSUPPORTED_CAPABILITY",
    "INVALID_REQUEST",
    "PROVIDER_FAILURE",
    "UNKNOWN_OUTCOME",
    "NOT_STARTED",
]


class ProviderError(ContractModel):
    """Sanitized diagnostic classification without retry or dispatch authority."""

    kind: ProviderErrorKind
    message: NonBlankText
    observed_at: AwareUtcTimestamp
    native_code: ProviderText | None = None


class QuotaObservation(ContractModel):
    """Independent billing and quota observations; reset time is only a hint."""

    availability: Literal["AVAILABLE", "EXHAUSTED", "UNKNOWN"] = "UNKNOWN"
    observed_at: AwareUtcTimestamp | None = None
    reset_at: AwareUtcTimestamp | None = None
    billing: Literal["SUBSCRIPTION_INCLUDED", "METERED", "UNKNOWN"] = "UNKNOWN"
    quota_evidence: ProviderObservationEvidence | None = None
    billing_evidence: ProviderObservationEvidence | None = None

    @model_validator(mode="after")
    def validate_observation(self) -> QuotaObservation:
        if self.availability != "UNKNOWN" and self.quota_evidence is None:
            raise ValueError("known quota availability requires quota_evidence")
        if self.billing != "UNKNOWN" and self.billing_evidence is None:
            raise ValueError("known billing state requires billing_evidence")
        if self.quota_evidence is not None and self.observed_at != self.quota_evidence.observed_at:
            raise ValueError("quota evidence time must match observed_at")
        return self


class ProviderObservationEvidence(ContractModel):
    """Provenance for quota/billing data; model turns require explicit authorization."""

    source: Literal["READ_ONLY_SNAPSHOT", "MODEL_PROBE", "DECLARATION", "TEST_FIXTURE"]
    reference: NonBlankText
    observed_at: AwareUtcTimestamp
    authorized_model_probe: Annotated[bool, Field(strict=True)] = False
    test_only: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def validate_probe_authorization(self) -> ProviderObservationEvidence:
        if self.source == "MODEL_PROBE" and not self.authorized_model_probe:
            raise ValueError("model probe evidence requires explicit authorization")
        if self.source == "TEST_FIXTURE" and not self.test_only:
            raise ValueError("test fixture evidence must be labeled test_only")
        return self


class ProviderExecutionResult(ContractModel):
    """Correlated terminal result with explicit effect and process uncertainty."""

    request_id: OpaqueId
    scope: RunScope
    attempt_id: OpaqueId
    outcome: Literal["SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
    started_at: AwareUtcTimestamp | None = None
    finished_at: AwareUtcTimestamp | None = None
    observed_at: AwareUtcTimestamp
    process_terminated: Annotated[bool, Field(strict=True)] | None = None
    effects: Literal["NONE", "COMPLETE", "PARTIAL", "UNKNOWN"] = "UNKNOWN"
    artifacts: tuple[ArtifactReference, ...] = ()
    error: ProviderError | None = None
    quota: QuotaObservation | None = None
    provider_session_ref: ProviderText | None = None
    observed_cli_version: ProviderText | None = None

    @model_serializer(mode="wrap")
    def serialize_without_absent_session_ref(
        self, handler: SerializerFunctionWrapHandler
    ) -> dict[str, Any]:
        """Omit absent optional audit fields so earlier canonical dumps stay byte-identical."""
        data: dict[str, Any] = handler(self)
        for key in ("provider_session_ref", "observed_cli_version"):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    @model_validator(mode="after")
    def validate_result(self) -> ProviderExecutionResult:
        if self.started_at is not None and self.started_at > self.observed_at:
            raise ValueError("result started_at cannot follow observed_at")
        if (
            self.finished_at is not None
            and self.started_at is not None
            and self.started_at > self.finished_at
        ):
            raise ValueError("result started_at cannot follow finished_at")
        if self.finished_at is not None and self.finished_at > self.observed_at:
            raise ValueError("result finished_at cannot follow observed_at")
        if self.outcome != "UNKNOWN" and self.finished_at is None:
            raise ValueError("known terminal outcomes require finished_at")
        if self.outcome == "SUCCEEDED" and (
            self.started_at is None
            or self.error is not None
            or self.effects not in {"NONE", "COMPLETE"}
        ):
            raise ValueError("successful results require known effects and no error")
        if self.outcome == "UNKNOWN" and self.effects != "UNKNOWN":
            raise ValueError("unknown results require unknown effects")
        if self.error is not None and self.error.observed_at > self.observed_at:
            raise ValueError("error cannot be observed after its result")
        if self.error is not None and self.error.kind == "UNKNOWN_OUTCOME":
            if self.outcome != "UNKNOWN":
                raise ValueError("unknown-outcome errors require an unknown result")
        elif self.outcome == "UNKNOWN" and self.error is not None:
            if self.error.kind not in {"TIMEOUT", "CANCELLATION"}:
                raise ValueError("unknown results cannot carry a definitive error classification")
        if (
            self.outcome == "CANCELLED"
            and self.error is not None
            and self.error.kind != "CANCELLATION"
        ):
            raise ValueError("cancelled results cannot carry a non-cancellation error")
        if self.error is not None and self.error.kind == "CANCELLATION":
            if self.outcome not in {"CANCELLED", "UNKNOWN"}:
                raise ValueError("cancellation causes require cancelled or unknown outcome")
        if self.error is not None and self.error.kind == "TIMEOUT":
            if self.outcome not in {"FAILED", "UNKNOWN"}:
                raise ValueError("timeout causes require failed or unknown outcome")
        if self.error is not None and self.error.kind == "VERIFIED_QUOTA":
            if self.quota is None or self.quota.availability != "EXHAUSTED":
                raise ValueError("verified-quota errors require exhausted quota evidence")
        if self.error is not None and self.error.kind not in {
            "CANCELLATION",
            "TIMEOUT",
            "UNKNOWN_OUTCOME",
        }:
            if self.outcome != "FAILED":
                raise ValueError("definitive provider errors require a failed result")
        if len({(item.artifact_id, item.scope) for item in self.artifacts}) != len(self.artifacts):
            raise ValueError("result artifact references must be unique")
        if any(item.scope != self.scope for item in self.artifacts):
            raise ValueError("result artifacts must have the request RunScope")
        return self


class ProviderEventBatch(ContractModel):
    """Validated event sequence and its sole terminal result, when present."""

    request: ProviderExecutionRequest
    events: tuple[ProviderEvent, ...] = ()
    result: ProviderExecutionResult | None = None

    @model_validator(mode="after")
    def validate_event_order(self) -> ProviderEventBatch:
        prior_time: AwareUtcTimestamp | None = None
        terminal_seen = False
        for index, event in enumerate(self.events):
            if event.request_id != self.request.request_id or event.scope != self.request.scope:
                raise ValueError("event identity must match request")
            if event.attempt_id != self.request.attempt_id:
                raise ValueError("event Attempt must match request")
            if event.sequence != index:
                raise ValueError("event sequences must start at zero and be contiguous")
            if prior_time is not None and event.occurred_at < prior_time:
                raise ValueError("event chronology must be nondecreasing")
            if terminal_seen:
                raise ValueError("events cannot follow a terminal event")
            if isinstance(event.payload, ProviderTerminalPayload):
                terminal_seen = True
            prior_time = event.occurred_at
        if self.result is not None:
            if (
                self.result.request_id != self.request.request_id
                or self.result.scope != self.request.scope
            ):
                raise ValueError("result identity must match request")
            if self.result.attempt_id != self.request.attempt_id:
                raise ValueError("result Attempt must match request")
            if self.events and self.events[-1].occurred_at > self.result.observed_at:
                raise ValueError("result cannot be observed before its event prefix")
            if terminal_seen:
                terminal = self.events[-1].payload
                assert isinstance(terminal, ProviderTerminalPayload)
                if terminal.outcome != self.result.outcome:
                    raise ValueError("terminal event and result outcomes must match")
        elif terminal_seen:
            raise ValueError("terminal event requires a result")
        return self
