"""Offline tests for provider exchange contracts."""

from datetime import UTC, datetime, timedelta
from typing import Literal

import pytest
from pydantic import ValidationError

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ArtifactReference,
    CapabilityDeclaration,
    CapabilityEvidence,
    CapabilitySet,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    ProviderError,
    ProviderEvent,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderIdentity,
    ProviderObservationEvidence,
    ProviderProgressPayload,
    ProviderTerminalPayload,
    QuotaObservation,
    RoleDefinition,
    RunScope,
    validate_request_capabilities,
    validate_request_lineage,
)
from agent_harness.contracts.execution import AttemptRecord

NOW = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)
SCOPE = RunScope(project_id="project.fixture", task_id="task.fixture", run_id="run.fixture")
PROVIDER = ProviderIdentity(
    provider_id="provider.fixture",
    adapter_id="adapter.fixture",
    adapter_version="1.2.0",
    provider_version="2026-10",
)


def make_snapshot() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=SCOPE.project_id,
        config_revision=1,
        name="Fixture project",
        workspace_ref="workspace:fixture",
        project_type="test",
        enabled_role_ids=("role.fixture",),
        enabled_agent_ids=("agent.fixture",),
    )
    role = RoleDefinition(role_id="role.fixture", revision=1, name="Fixture role")
    agent = AgentDefinition(
        agent_id="agent.fixture",
        revision=1,
        name="Fixture agent",
        role_id=role.role_id,
        role_revision=1,
        provider_id=PROVIDER.provider_id,
        profile_id="profile.fixture",
    )
    profile = AccountProfile(
        profile_id=agent.profile_id,
        revision=1,
        name="Fixture profile",
        provider_id=agent.provider_id,
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.fixture",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.fixture", revision=1, text="User text remains untouched."
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_attempt(**changes: object) -> AttemptRecord:
    values: dict[str, object] = {
        "attempt_id": "attempt.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "agent_id": "agent.fixture",
        "provider_id": PROVIDER.provider_id,
        "profile_id": "profile.fixture",
        "attempt_number": 1,
        "outcome": "PENDING",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return AttemptRecord.model_validate(values)


def make_request(**changes: object) -> ProviderExecutionRequest:
    values: dict[str, object] = {
        "request_id": "request.fixture",
        "snapshot_id": "snapshot.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "attempt_id": "attempt.fixture",
        "agent_id": "agent.fixture",
        "profile_id": "profile.fixture",
        "provider": PROVIDER,
        "instructions": "Use exactly this user text: \u03c0 \n keep spacing.",
        "workspace_ref": "workspace:fixture",
        "model_selection": "opaque:model/selected",
        "timeout_seconds": 30,
        "required_capability_ids": ("execution.structured_output",),
    }
    values.update(changes)
    return ProviderExecutionRequest.model_validate(values)


ProviderOutcome = Literal["SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
ProviderEffects = Literal["NONE", "COMPLETE", "PARTIAL", "UNKNOWN"]


def make_event_batch(outcome: ProviderOutcome = "SUCCEEDED") -> ProviderEventBatch:
    request = make_request()
    event = ProviderEvent(
        request_id=request.request_id,
        scope=SCOPE,
        attempt_id=request.attempt_id,
        sequence=0,
        occurred_at=NOW,
        payload=ProviderTerminalPayload(outcome=outcome),
    )
    effects: ProviderEffects = "COMPLETE" if outcome == "SUCCEEDED" else "PARTIAL"
    error = (
        None
        if outcome == "SUCCEEDED"
        else ProviderError(kind="PROVIDER_FAILURE", message="Fixture failure", observed_at=NOW)
    )
    result = ProviderExecutionResult(
        request_id=request.request_id,
        scope=SCOPE,
        attempt_id=request.attempt_id,
        outcome=outcome,
        started_at=NOW,
        finished_at=NOW,
        observed_at=NOW,
        effects=effects,
        error=error,
    )
    return ProviderEventBatch(request=request, events=(event,), result=result)


def evidence(
    source: Literal["TEST", "DOCUMENTATION", "OBSERVATION"] = "TEST",
) -> CapabilityEvidence:
    return CapabilityEvidence(
        source=source,
        reference="offline fixture assertion",
        observed_at=NOW,
        test_only=source == "TEST",
    )


def test_request_lineage_and_explicit_input_round_trip() -> None:
    request = make_request()
    validate_request_lineage(request, make_snapshot(), make_attempt())
    restored = ProviderExecutionRequest.model_validate_json(request.model_dump_json())
    assert restored == request
    assert restored.instructions == "Use exactly this user text: \u03c0 \n keep spacing."
    schema = ProviderExecutionRequest.model_json_schema()
    assert schema["properties"]["provider"]["$ref"].endswith("ProviderIdentity")


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"timeout_seconds": True},
        {"timeout_seconds": 0},
        {"timeout_seconds": 1.0},
        {"native_session_id": "must-not-be-added"},
    ],
)
def test_invalid_request_versions_scalars_and_extra_fields(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_request(**payload)


def test_frozen_nested_values_and_list_detachment() -> None:
    evidence_data = evidence().model_dump()
    caps = [
        CapabilityDeclaration(
            capability_id="isolation.native_config",
            status="SUPPORTED",
            evidence=CapabilityEvidence.model_validate(evidence_data),
        )
    ]
    model = CapabilitySet.model_validate({"provider": PROVIDER, "capabilities": caps})
    caps.clear()
    assert len(model.capabilities) == 1
    with pytest.raises(ValidationError):
        setattr(model.capabilities[0], "status", "UNKNOWN")
    with pytest.raises(ValidationError):
        setattr(model.capabilities[0].evidence, "reference", "changed")


@pytest.mark.parametrize(
    "changes",
    [
        {"snapshot_id": "snapshot.other"},
        {
            "scope": RunScope(
                project_id="project.other", task_id="task.fixture", run_id="run.fixture"
            )
        },
        {"step_id": "step.other"},
        {"attempt_id": "attempt.other"},
        {"agent_id": "agent.other"},
        {"profile_id": "profile.other"},
        {
            "provider": ProviderIdentity(
                provider_id="provider.other", adapter_id="adapter.fixture", adapter_version="1"
            )
        },
        {"workspace_ref": "workspace:other"},
    ],
)
def test_request_lineage_mismatches_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        validate_request_lineage(make_request(**changes), make_snapshot(), make_attempt())


def test_capability_status_evidence_and_provider_match() -> None:
    supported = CapabilitySet(
        provider=PROVIDER,
        capabilities=(
            CapabilityDeclaration(
                capability_id="execution.structured_output", status="SUPPORTED", evidence=evidence()
            ),
        ),
    )
    validate_request_capabilities(make_request(), supported)
    for status in ("UNKNOWN", "UNSUPPORTED"):
        caps = CapabilitySet(
            provider=PROVIDER,
            capabilities=(
                CapabilityDeclaration(capability_id="execution.structured_output", status=status),
            ),
        )
        with pytest.raises(ValueError, match="not supported"):
            validate_request_capabilities(make_request(), caps)
    with pytest.raises(ValueError, match="not supported"):
        validate_request_capabilities(make_request(), CapabilitySet(provider=PROVIDER))
    with pytest.raises(ValueError, match="identity"):
        validate_request_capabilities(
            make_request(),
            CapabilitySet(
                provider=ProviderIdentity(
                    provider_id="provider.fixture", adapter_id="adapter.other", adapter_version="1"
                )
            ),
        )
    with pytest.raises(ValidationError):
        CapabilityDeclaration(capability_id="isolation.native_config", status="SUPPORTED")


@pytest.mark.parametrize(
    "kind",
    [
        "AUTHENTICATION",
        "VERIFIED_QUOTA",
        "TRANSIENT_FAILURE",
        "TIMEOUT",
        "CANCELLATION",
        "UNSUPPORTED_CAPABILITY",
        "INVALID_REQUEST",
        "PROVIDER_FAILURE",
        "UNKNOWN_OUTCOME",
    ],
)
def test_error_cases_are_distinct(kind: str) -> None:
    error = ProviderError.model_validate(
        {"kind": kind, "message": "Fixture diagnostic", "observed_at": NOW}
    )
    assert ProviderError.model_validate_json(error.model_dump_json()).kind == kind


def test_partial_unknown_effects_and_quota_reset_are_data_only() -> None:
    partial = ProviderExecutionResult(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        outcome="FAILED",
        finished_at=NOW,
        effects="PARTIAL",
        observed_at=NOW,
        process_terminated=None,
        error=ProviderError(kind="TIMEOUT", message="Timed out", observed_at=NOW),
        quota=QuotaObservation(
            availability="UNKNOWN", reset_at=NOW + timedelta(hours=1), billing="UNKNOWN"
        ),
    )
    assert partial.process_terminated is None
    unknown = ProviderExecutionResult(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        outcome="UNKNOWN",
        finished_at=NOW,
        effects="UNKNOWN",
        observed_at=NOW,
        error=ProviderError(kind="UNKNOWN_OUTCOME", message="Outcome unclear", observed_at=NOW),
    )
    assert unknown.started_at is None
    unknown_without_confirmed_finish = ProviderExecutionResult(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        error=ProviderError(kind="UNKNOWN_OUTCOME", message="Not confirmed", observed_at=NOW),
    )
    assert unknown_without_confirmed_finish.finished_at is None
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="UNKNOWN",
            finished_at=NOW,
            effects="NONE",
            observed_at=NOW,
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="SUCCEEDED",
            finished_at=NOW,
            effects="COMPLETE",
            observed_at=NOW,
            error=ProviderError(kind="PROVIDER_FAILURE", message="Contradiction", observed_at=NOW),
        )


@pytest.mark.parametrize("cause", ["TIMEOUT", "CANCELLATION"])
def test_unresolved_timeout_or_cancellation_preserves_cause(cause: str) -> None:
    result = ProviderExecutionResult.model_validate(
        {
            "request_id": "request.fixture",
            "scope": SCOPE.model_dump(),
            "attempt_id": "attempt.fixture",
            "outcome": "UNKNOWN",
            "observed_at": NOW,
            "process_terminated": None,
            "effects": "UNKNOWN",
            "error": {"kind": cause, "message": "No confirmed termination", "observed_at": NOW},
        }
    )
    assert result.error is not None and result.error.kind == cause
    assert result.finished_at is None


def test_unknown_outcome_still_rejects_definitive_failure_cause() -> None:
    with pytest.raises(ValidationError):
        ProviderExecutionResult.model_validate(
            {
                "request_id": "request.fixture",
                "scope": SCOPE.model_dump(),
                "attempt_id": "attempt.fixture",
                "outcome": "UNKNOWN",
                "observed_at": NOW,
                "effects": "UNKNOWN",
                "error": {
                    "kind": "PROVIDER_FAILURE",
                    "message": "Definitive failure",
                    "observed_at": NOW,
                },
            }
        )


def test_timeout_cause_cannot_claim_cancelled_outcome() -> None:
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="CANCELLED",
            finished_at=NOW,
            observed_at=NOW,
            error=ProviderError(kind="TIMEOUT", message="Timed out", observed_at=NOW),
        )


def test_outcome_error_and_effect_invariants() -> None:
    no_external_effects = ProviderExecutionResult(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        outcome="SUCCEEDED",
        started_at=NOW,
        finished_at=NOW,
        observed_at=NOW,
        effects="NONE",
    )
    assert no_external_effects.effects == "NONE"
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="CANCELLED",
            finished_at=NOW,
            observed_at=NOW,
            error=ProviderError(kind="AUTHENTICATION", message="Auth failed", observed_at=NOW),
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="SUCCEEDED",
            finished_at=NOW,
            observed_at=NOW,
            effects="NONE",
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="UNKNOWN",
            started_at=NOW + timedelta(seconds=1),
            observed_at=NOW,
            effects="UNKNOWN",
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="FAILED",
            finished_at=NOW,
            observed_at=NOW,
            effects="NONE",
            error=ProviderError(kind="UNKNOWN_OUTCOME", message="Unclear", observed_at=NOW),
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="FAILED",
            finished_at=NOW,
            observed_at=NOW,
            effects="NONE",
            error=ProviderError(
                kind="TRANSIENT_FAILURE",
                message="Late diagnostic",
                observed_at=NOW + timedelta(seconds=1),
            ),
        )
    with pytest.raises(ValidationError):
        ProviderExecutionResult(
            request_id="request.fixture",
            scope=SCOPE,
            attempt_id="attempt.fixture",
            outcome="FAILED",
            finished_at=NOW,
            observed_at=NOW,
            effects="PARTIAL",
            artifacts=(
                ArtifactReference(
                    artifact_id="artifact.fixture",
                    scope=RunScope(
                        project_id=SCOPE.project_id,
                        task_id=SCOPE.task_id,
                        run_id="run.other",
                    ),
                ),
            ),
        )


def test_quota_and_billing_evidence_are_separate_and_probe_is_authorized() -> None:
    quota_evidence = ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT", reference="snapshot fixture", observed_at=NOW
    )
    billing_evidence = ProviderObservationEvidence(
        source="DECLARATION", reference="profile fixture", observed_at=NOW
    )
    observation = QuotaObservation(
        availability="AVAILABLE",
        observed_at=NOW,
        quota_evidence=quota_evidence,
        billing="SUBSCRIPTION_INCLUDED",
        billing_evidence=billing_evidence,
    )
    assert observation.availability == "AVAILABLE"
    with pytest.raises(ValidationError):
        ProviderObservationEvidence(
            source="MODEL_PROBE", reference="not authorized", observed_at=NOW
        )
    with pytest.raises(ValidationError):
        QuotaObservation(availability="EXHAUSTED", observed_at=NOW)


def test_batch_correlates_order_and_terminal_outcome() -> None:
    batch = make_event_batch()
    assert ProviderEventBatch.model_validate_json(batch.model_dump_json()) == batch
    progress = ProviderEvent(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        sequence=0,
        occurred_at=NOW,
        payload=ProviderProgressPayload(message="Working"),
    )
    terminal = batch.events[0].model_copy(
        update={"sequence": 1, "occurred_at": NOW + timedelta(seconds=2)}
    )
    assert batch.result is not None
    result = batch.result.model_copy(
        update={
            "finished_at": NOW + timedelta(seconds=1),
            "observed_at": NOW + timedelta(seconds=3),
        }
    )
    valid = ProviderEventBatch(request=batch.request, events=(progress, terminal), result=result)
    assert len(valid.events) == 2
    assert ProviderEventBatch(request=batch.request, result=batch.result).events == ()
    progress_prefix = ProviderEvent(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        sequence=0,
        occurred_at=NOW,
        payload=ProviderProgressPayload(message="Progress without terminal receipt"),
    )
    assert (
        ProviderEventBatch(
            request=batch.request, events=(progress_prefix,), result=batch.result
        ).result
        == batch.result
    )


@pytest.mark.parametrize(
    "case",
    [
        "wrong_request",
        "wrong_attempt",
        "duplicate_sequence",
        "bad_chronology",
        "after_terminal",
        "terminal_without_result",
        "duplicate_terminal",
        "mismatch_outcome",
        "late_prefix",
    ],
)
def test_invalid_event_batch_rejected(case: str) -> None:
    batch = make_event_batch()
    progress = ProviderEvent(
        request_id="request.fixture",
        scope=SCOPE,
        attempt_id="attempt.fixture",
        sequence=0,
        occurred_at=NOW,
        payload=ProviderProgressPayload(message="Working"),
    )
    terminal = batch.events[0]
    events: tuple[ProviderEvent, ...] = (terminal,)
    result = batch.result
    assert result is not None
    if case == "wrong_request":
        events = (terminal.model_copy(update={"request_id": "request.other"}),)
    elif case == "wrong_attempt":
        events = (terminal.model_copy(update={"attempt_id": "attempt.other"}),)
    elif case == "duplicate_sequence":
        events = (progress, terminal.model_copy(update={"sequence": 0}))
    elif case == "bad_chronology":
        events = (
            progress.model_copy(update={"occurred_at": NOW + timedelta(seconds=2)}),
            terminal.model_copy(update={"sequence": 1}),
        )
    elif case == "after_terminal":
        events = (
            terminal,
            progress.model_copy(update={"sequence": 1, "occurred_at": NOW + timedelta(seconds=1)}),
        )
        result = None
    elif case == "terminal_without_result":
        events = (terminal,)
        result = None
    elif case == "duplicate_terminal":
        events = (
            terminal,
            terminal.model_copy(update={"sequence": 1, "occurred_at": NOW + timedelta(seconds=1)}),
        )
    elif case == "mismatch_outcome":
        result = result.model_copy(
            update={
                "outcome": "FAILED",
                "effects": "PARTIAL",
                "error": ProviderError(kind="PROVIDER_FAILURE", message="Failure", observed_at=NOW),
            }
        )
    elif case == "late_prefix":
        events = (progress.model_copy(update={"occurred_at": NOW + timedelta(seconds=1)}),)
    with pytest.raises(ValidationError):
        ProviderEventBatch(request=batch.request, events=events, result=result)
