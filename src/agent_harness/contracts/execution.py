"""Pure, immutable contracts for task and execution records."""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import (
    BeforeValidator,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    DisplayTitle,
    Name,
    NonBlankText,
    OpaqueId,
    require_unique,
)
from agent_harness.contracts.configuration import ConfigurationSnapshot

TaskState = Literal[
    "PENDING",
    "RUNNING",
    "WAITING_FOR_QUOTA",
    "WAITING_FOR_APPROVAL",
    "RECOVERING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
]
AttemptOutcome = Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
ActionOutcome = Literal["PLANNED", "DISPATCHED", "SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"]
ApprovalDecision = Literal["PENDING", "APPROVED", "DENIED", "REVOKED"]
RunnerKind = Literal["FIXTURE", "PRODUCT"]
StepEndReason = Literal["QUOTA", "LIMIT_REACHED"]
ReconcilerKind = Literal["RUNNER", "USER"]
Sha256Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
GitCommitId = Annotated[
    str, StringConstraints(strict=True, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
]
PositiveInteger = Annotated[int, Field(strict=True, gt=0)]
NonNegativeInteger = Annotated[int, Field(strict=True, ge=0)]
MAX_JSON_NESTING = 256

_TERMINAL_TASK_STATES = {"COMPLETED", "FAILED", "CANCELLED"}


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


def _parse_finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("JSON number overflows to a non-finite float")
    try:
        if Decimal(value) != Decimal(str(number)):
            raise ValueError("JSON decimal is not preserved by finite-float conversion")
    except InvalidOperation as error:
        raise ValueError("JSON decimal is outside the supported numeric boundary") from error
    return number


def _unique_object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _check_json_nesting(value: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for character in value:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > MAX_JSON_NESTING:
                raise ValueError("arguments_json exceeds the supported nesting depth")
        elif character in "]}":
            depth -= 1


def _reject_surrogates(value: object) -> None:
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, str):
            if any(0xD800 <= ord(character) <= 0xDFFF for character in current):
                raise ValueError("JSON strings must not contain unpaired Unicode surrogates")
        elif isinstance(current, dict):
            pending.extend(current.keys())
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)


def _canonical_json_object(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("arguments_json must be a JSON object string")
    try:
        _check_json_nesting(value)
        decoded = json.loads(
            value,
            object_pairs_hook=_unique_object_pairs,
            parse_constant=_reject_constant,
            parse_float=_parse_finite_float,
        )
        if not isinstance(decoded, dict):
            raise ValueError("arguments_json root must be an object")
        _reject_surrogates(decoded)
        return json.dumps(
            decoded,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (OverflowError, RecursionError, UnicodeError) as error:
        raise ValueError("arguments_json is outside the supported JSON boundary") from error


CanonicalJsonObject = Annotated[str, BeforeValidator(_canonical_json_object)]


class RunScope(ContractModel):
    """Explicit project/task/run lineage carried by every nested record."""

    project_id: OpaqueId
    task_id: OpaqueId
    run_id: OpaqueId


class ArtifactReference(ContractModel):
    """Artifact identity with the scope that produced it."""

    artifact_id: OpaqueId
    scope: RunScope


class TaskRecord(ContractModel):
    task_id: OpaqueId
    project_id: OpaqueId
    snapshot_id: OpaqueId
    goal: NonBlankText
    display_title: DisplayTitle | None = Field(default=None, exclude_if=lambda value: value is None)
    constraints: tuple[NonBlankText, ...] = ()
    acceptance_criteria: tuple[NonBlankText, ...] = ()
    state: TaskState = "PENDING"
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    finished_at: AwareUtcTimestamp | None = None
    result_artifact_refs: tuple[ArtifactReference, ...] = ()
    validation_artifact_refs: tuple[ArtifactReference, ...] = ()
    runner_kind: RunnerKind = "FIXTURE"

    @model_serializer(mode="wrap")
    def _omit_fixture_runner_kind(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Omit the default runner kind so FIXTURE Task JSON and digests stay byte-identical."""
        data: dict[str, Any] = handler(self)
        if data.get("runner_kind") == "FIXTURE":
            data.pop("runner_kind", None)
        return data

    @model_validator(mode="after")
    def validate_task_timestamps_and_completion(self) -> TaskRecord:
        if self.updated_at < self.created_at:
            raise ValueError("Task updated_at cannot precede created_at")
        if self.state in _TERMINAL_TASK_STATES:
            if self.finished_at is None:
                raise ValueError("terminal Tasks require finished_at")
            if self.finished_at < self.created_at:
                raise ValueError("Task finished_at cannot precede created_at")
            if self.finished_at > self.updated_at:
                raise ValueError("Task finished_at cannot follow updated_at")
        elif self.finished_at is not None:
            raise ValueError("nonterminal Tasks cannot claim finished_at")
        if self.state == "COMPLETED":
            if not self.acceptance_criteria:
                raise ValueError("completed Tasks require acceptance_criteria")
            if not self.validation_artifact_refs:
                raise ValueError("completed Tasks require validation artifact references")
        return self


class RunRecord(ContractModel):
    scope: RunScope
    snapshot_id: OpaqueId
    state: TaskState
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    finished_at: AwareUtcTimestamp | None = None
    checkpoint_ref: OpaqueId | None = None
    end_reason: StepEndReason | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_end_reason(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Omit an absent end_reason so earlier Run JSON and digests stay byte-identical."""
        data: dict[str, Any] = handler(self)
        if data.get("end_reason") is None:
            data.pop("end_reason", None)
        return data

    @model_validator(mode="after")
    def validate_run_timestamps(self) -> RunRecord:
        if self.end_reason is not None and self.state != "FAILED":
            raise ValueError("a Run end_reason requires the FAILED state")
        if self.updated_at < self.created_at:
            raise ValueError("Run updated_at cannot precede created_at")
        if self.state in _TERMINAL_TASK_STATES:
            if self.finished_at is None:
                raise ValueError("terminal Runs require finished_at")
            if self.finished_at < self.created_at:
                raise ValueError("Run finished_at cannot precede created_at")
            if self.finished_at > self.updated_at:
                raise ValueError("Run finished_at cannot follow updated_at")
        elif self.finished_at is not None:
            raise ValueError("nonterminal Runs cannot claim finished_at")
        return self


class StepRecord(ContractModel):
    step_id: OpaqueId
    scope: RunScope
    description: NonBlankText
    agent_id: OpaqueId | None = None
    state: TaskState = "PENDING"
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    finished_at: AwareUtcTimestamp | None = None
    end_reason: StepEndReason | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_end_reason(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Omit an absent end_reason so earlier Step JSON and digests stay byte-identical."""
        data: dict[str, Any] = handler(self)
        if data.get("end_reason") is None:
            data.pop("end_reason", None)
        return data

    @model_validator(mode="after")
    def validate_step_timestamps(self) -> StepRecord:
        if self.end_reason is not None and self.state != "FAILED":
            raise ValueError("a Step end_reason requires the FAILED state")
        if self.updated_at < self.created_at:
            raise ValueError("Step updated_at cannot precede created_at")
        if self.state in _TERMINAL_TASK_STATES:
            if self.finished_at is None:
                raise ValueError("terminal Steps require finished_at")
            if self.finished_at < self.created_at:
                raise ValueError("Step finished_at cannot precede created_at")
            if self.finished_at > self.updated_at:
                raise ValueError("Step finished_at cannot follow updated_at")
        elif self.finished_at is not None:
            raise ValueError("nonterminal Steps cannot claim finished_at")
        return self


ReconciliationReason = Annotated[NonBlankText, Field(max_length=1024)]


class ConfiningRule(ContractModel):
    """The M2-02 rule, named by the caller, that confines one ALLOWed action to the workspace."""

    action_id: OpaqueId
    rule_id: OpaqueId


class AttemptReconciliation(ContractModel):
    """Recorded decision that resolves an UNKNOWN Attempt as FAILED with effects UNKNOWN."""

    actor_kind: ReconcilerKind
    actor_id: OpaqueId
    decided_at: AwareUtcTimestamp
    reason: ReconciliationReason
    workspace_commit_id: GitCommitId
    effects: Literal["UNKNOWN"] = "UNKNOWN"
    confining_rules: tuple[ConfiningRule, ...] = ()

    @model_validator(mode="after")
    def validate_confining_rules(self) -> AttemptReconciliation:
        if self.actor_kind == "USER" and self.confining_rules:
            raise ValueError("a user reconciliation names no confining rules")
        require_unique(tuple(rule.action_id for rule in self.confining_rules), "confining_rules")
        return self


class AttemptRecord(ContractModel):
    attempt_id: OpaqueId
    scope: RunScope
    step_id: OpaqueId
    agent_id: OpaqueId
    provider_id: OpaqueId
    profile_id: OpaqueId
    attempt_number: PositiveInteger
    outcome: AttemptOutcome
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    started_at: AwareUtcTimestamp | None = None
    finished_at: AwareUtcTimestamp | None = None
    reconciliation: AttemptReconciliation | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_reconciliation(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Omit an absent reconciliation so earlier Attempt JSON and digests stay byte-identical."""
        data: dict[str, Any] = handler(self)
        if data.get("reconciliation") is None:
            data.pop("reconciliation", None)
        return data

    @model_validator(mode="after")
    def validate_attempt_timestamps(self) -> AttemptRecord:
        if self.reconciliation is not None:
            if self.outcome != "FAILED" or self.finished_at != self.reconciliation.decided_at:
                raise ValueError(
                    "a reconciled Attempt is FAILED and finishes at the reconciliation time"
                )
        if self.updated_at < self.created_at:
            raise ValueError("Attempt updated_at cannot precede created_at")
        if self.started_at is not None and self.started_at < self.created_at:
            raise ValueError("Attempt started_at cannot precede created_at")
        if self.started_at is not None and self.started_at > self.updated_at:
            raise ValueError("Attempt started_at cannot follow updated_at")
        if self.outcome == "PENDING":
            if self.started_at is not None or self.finished_at is not None:
                raise ValueError("pending Attempts cannot claim start or finish times")
        elif self.outcome == "RUNNING":
            if self.started_at is None or self.finished_at is not None:
                raise ValueError("running Attempts require started_at and no finished_at")
        elif self.outcome == "SUCCEEDED":
            if self.started_at is None or self.finished_at is None:
                raise ValueError("successful Attempts require start and finish times")
        elif self.outcome in {"FAILED", "CANCELLED"} and self.finished_at is None:
            raise ValueError("failed or cancelled Attempts require finished_at")
        if self.finished_at is not None:
            if self.finished_at < self.created_at:
                raise ValueError("Attempt finished_at cannot precede created_at")
            if self.started_at is not None and self.finished_at < self.started_at:
                raise ValueError("Attempt finished_at cannot precede started_at")
            if self.finished_at > self.updated_at:
                raise ValueError("Attempt finished_at cannot follow updated_at")
        return self


class ActionIntent(ContractModel):
    action_id: OpaqueId
    scope: RunScope
    step_id: OpaqueId
    attempt_id: OpaqueId
    agent_id: OpaqueId
    snapshot_id: OpaqueId
    operation: NonBlankText
    target: NonBlankText
    arguments_json: CanonicalJsonObject
    idempotency_key: NonBlankText | None = None

    @property
    def fingerprint(self) -> str:
        """Return the schema-v1 digest for all immutable intent identity and arguments."""
        payload = {
            "encoding": "agent-harness-action-intent-v1",
            "intent": {
                "schema_version": self.schema_version,
                "action_id": self.action_id,
                "scope": {
                    "project_id": self.scope.project_id,
                    "task_id": self.scope.task_id,
                    "run_id": self.scope.run_id,
                },
                "step_id": self.step_id,
                "attempt_id": self.attempt_id,
                "agent_id": self.agent_id,
                "snapshot_id": self.snapshot_id,
                "operation": self.operation,
                "target": self.target,
                "arguments_json": self.arguments_json,
                "idempotency_key": self.idempotency_key,
            },
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("ascii")
        return hashlib.sha256(encoded).hexdigest()


class ActionRecord(ContractModel):
    intent: ActionIntent
    outcome: ActionOutcome = "PLANNED"
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    dispatched_at: AwareUtcTimestamp | None = None
    finished_at: AwareUtcTimestamp | None = None
    result_artifact_ids: tuple[OpaqueId, ...] = ()

    @model_validator(mode="after")
    def validate_action_timestamps_and_artifacts(self) -> ActionRecord:
        if self.updated_at < self.created_at:
            raise ValueError("Action updated_at cannot precede created_at")
        if self.outcome == "PLANNED":
            if self.dispatched_at is not None or self.finished_at is not None:
                raise ValueError("planned Actions cannot claim dispatch or finish times")
        elif self.outcome == "DISPATCHED":
            if self.dispatched_at is None or self.finished_at is not None:
                raise ValueError("dispatched Actions require dispatched_at and no finished_at")
        elif self.outcome == "SUCCEEDED":
            if self.dispatched_at is None or self.finished_at is None:
                raise ValueError("successful Actions require dispatch and finish times")
        elif self.outcome in {"FAILED", "CANCELLED"} and self.finished_at is None:
            raise ValueError("failed or cancelled Actions require finished_at")
        if self.dispatched_at is not None:
            if self.dispatched_at < self.created_at or self.dispatched_at > self.updated_at:
                raise ValueError("Action dispatched_at must be between creation and update")
        if self.finished_at is not None:
            if self.finished_at < self.created_at:
                raise ValueError("Action finished_at cannot precede created_at")
            if self.dispatched_at is not None and self.finished_at < self.dispatched_at:
                raise ValueError("Action finished_at cannot precede dispatched_at")
            if self.finished_at > self.updated_at:
                raise ValueError("Action finished_at cannot follow updated_at")
        require_unique(self.result_artifact_ids, "result_artifact_ids")
        return self


class ApprovalBinding(ContractModel):
    scope: RunScope
    action_id: OpaqueId
    agent_id: OpaqueId
    snapshot_id: OpaqueId
    intent_fingerprint: Sha256Digest


class ApprovalRecord(ContractModel):
    approval_id: OpaqueId
    binding: ApprovalBinding
    request_actor_id: OpaqueId
    requested_at: AwareUtcTimestamp
    decision: ApprovalDecision = "PENDING"
    decision_actor_id: OpaqueId | None = None
    decided_at: AwareUtcTimestamp | None = None
    expires_at: AwareUtcTimestamp | None = None
    revoked_by_actor_id: OpaqueId | None = None
    revoked_at: AwareUtcTimestamp | None = None

    @model_validator(mode="after")
    def validate_approval_chronology(self) -> ApprovalRecord:
        has_decision = self.decision_actor_id is not None and self.decided_at is not None
        has_revocation = self.revoked_by_actor_id is not None and self.revoked_at is not None
        if (self.decision_actor_id is None) != (self.decided_at is None):
            raise ValueError("decision actor and time must be supplied together")
        if (self.revoked_by_actor_id is None) != (self.revoked_at is None):
            raise ValueError("revocation actor and time must be supplied together")

        if self.decision == "PENDING":
            if has_decision or self.expires_at is not None or has_revocation:
                raise ValueError("pending Approvals cannot contain decision, expiry, or revocation")
        elif self.decision in {"APPROVED", "DENIED"}:
            if not has_decision or has_revocation:
                raise ValueError(
                    "approved or denied Approvals require a decision and no revocation"
                )
        elif self.decision == "REVOKED":
            if not has_decision or not has_revocation:
                raise ValueError("revoked Approvals retain grant and revocation facts")
            if self.revoked_at is not None and self.decided_at is not None:
                if self.revoked_at <= self.decided_at:
                    raise ValueError("revocation must follow the original grant decision")

        if self.decision in {"APPROVED", "REVOKED"} and self.expires_at is None:
            raise ValueError("approved grants require an explicit expiry")

        if self.decided_at is not None and self.decided_at < self.requested_at:
            raise ValueError("approval decision cannot precede its request")
        if self.expires_at is not None:
            if self.decision not in {"APPROVED", "REVOKED"}:
                raise ValueError("only grants may carry an expiry")
            if self.decided_at is None or self.expires_at <= self.decided_at:
                raise ValueError("grant expiry must follow the grant decision")
        if self.revoked_at is not None and self.revoked_at < self.requested_at:
            raise ValueError("revocation cannot precede its request")
        return self


class ArtifactRecord(ContractModel):
    artifact_id: OpaqueId
    scope: RunScope
    locator: NonBlankText
    content_sha256: Sha256Digest
    byte_count: NonNegativeInteger
    media_type: Name | None = None
    created_at: AwareUtcTimestamp


class ExecutionBundle(ContractModel):
    """One-run aggregate with local reference checks, not a history store."""

    snapshot: ConfigurationSnapshot
    task: TaskRecord
    run: RunRecord
    steps: tuple[StepRecord, ...] = ()
    attempts: tuple[AttemptRecord, ...] = ()
    actions: tuple[ActionRecord, ...] = ()
    approvals: tuple[ApprovalRecord, ...] = ()
    artifacts: tuple[ArtifactRecord, ...] = ()

    @model_validator(mode="after")
    def validate_bundle_references(self) -> ExecutionBundle:
        scope = self.run.scope
        project_id = self.snapshot.project.project_id
        if self.task.project_id != project_id or scope.project_id != project_id:
            raise ValueError("snapshot, Task, and Run must share one Project")
        if self.task.task_id != scope.task_id:
            raise ValueError("Task and Run task_id values must match")
        if self.task.snapshot_id != self.snapshot.snapshot_id:
            raise ValueError("Task must reference the bundled configuration snapshot")
        if self.run.snapshot_id != self.snapshot.snapshot_id:
            raise ValueError("Run must reference the bundled configuration snapshot")
        if self.run.created_at < self.task.created_at:
            raise ValueError("Run cannot start before its Task")
        if self.run.updated_at > self.task.updated_at:
            raise ValueError("Run updates cannot follow the bundled Task update")
        if self.task.state in _TERMINAL_TASK_STATES and self.run.finished_at is None:
            raise ValueError("terminal Tasks require a finished current Run")
        if (
            self.task.finished_at is not None
            and self.run.finished_at is not None
            and self.run.finished_at > self.task.finished_at
        ):
            raise ValueError("Run must finish before its terminal Task")

        collection_ids = (
            (tuple(step.step_id for step in self.steps), "steps"),
            (tuple(attempt.attempt_id for attempt in self.attempts), "attempts"),
            (tuple(action.intent.action_id for action in self.actions), "actions"),
            (tuple(approval.approval_id for approval in self.approvals), "approvals"),
            (tuple(artifact.artifact_id for artifact in self.artifacts), "artifacts"),
        )
        for identifiers, label in collection_ids:
            require_unique(identifiers, label)

        steps_by_id = {step.step_id: step for step in self.steps}
        attempts_by_id = {attempt.attempt_id: attempt for attempt in self.attempts}
        actions_by_id = {action.intent.action_id: action for action in self.actions}
        artifacts_by_id = {artifact.artifact_id: artifact for artifact in self.artifacts}
        agents_by_id = {agent.agent_id: agent for agent in self.snapshot.agents}
        profiles_by_id = {profile.profile_id: profile for profile in self.snapshot.profiles}

        for step in self.steps:
            if step.scope != scope:
                raise ValueError("Steps must belong to the current Run scope")
            if step.created_at < self.run.created_at or step.updated_at > self.run.updated_at:
                raise ValueError("Step chronology must fit within its Run")
            if step.agent_id is not None and step.agent_id not in agents_by_id:
                raise ValueError("Step Agent must resolve in the configuration snapshot")

        attempt_numbers: set[tuple[str, int]] = set()
        for attempt in self.attempts:
            if attempt.scope != scope:
                raise ValueError("Attempts must belong to the current Run scope")
            resolved_step = steps_by_id.get(attempt.step_id)
            if (
                resolved_step is None
                or resolved_step.scope != scope
                or resolved_step.agent_id != attempt.agent_id
            ):
                raise ValueError("Attempt must match an assigned current-Run Step and Agent")
            if (
                attempt.created_at < resolved_step.created_at
                or attempt.updated_at > resolved_step.updated_at
            ):
                raise ValueError("Attempt chronology must fit within its Step")
            agent = agents_by_id.get(attempt.agent_id)
            profile = profiles_by_id.get(attempt.profile_id)
            if agent is None or profile is None:
                raise ValueError("Attempt Agent and Profile must resolve in the snapshot")
            if agent.provider_id != attempt.provider_id or agent.profile_id != attempt.profile_id:
                raise ValueError("Attempt provider and Profile must match its selected Agent")
            number_key = (attempt.step_id, attempt.attempt_number)
            if number_key in attempt_numbers:
                raise ValueError("attempt_number must be unique within each Step")
            attempt_numbers.add(number_key)

        for action in self.actions:
            intent = action.intent
            if intent.scope != scope or intent.snapshot_id != self.run.snapshot_id:
                raise ValueError("Action intent must belong to the current Run and snapshot")
            resolved_attempt = attempts_by_id.get(intent.attempt_id)
            resolved_step = steps_by_id.get(intent.step_id)
            if (
                resolved_attempt is None
                or resolved_step is None
                or resolved_attempt.step_id != intent.step_id
                or resolved_step.agent_id != intent.agent_id
                or resolved_attempt.agent_id != intent.agent_id
            ):
                raise ValueError("Action intent must match its current Step, Attempt, and Agent")
            if (
                action.created_at < resolved_attempt.created_at
                or action.updated_at > resolved_attempt.updated_at
            ):
                raise ValueError("Action chronology must fit within its Attempt")
            if intent.agent_id not in agents_by_id:
                raise ValueError("Action Agent must resolve in the configuration snapshot")
            for artifact_id in action.result_artifact_ids:
                artifact = artifacts_by_id.get(artifact_id)
                if artifact is None or artifact.scope != scope:
                    raise ValueError("Action result artifacts must resolve in the current Run")

        for approval in self.approvals:
            binding = approval.binding
            bound_action = actions_by_id.get(binding.action_id)
            if bound_action is None:
                raise ValueError("Approval binding must resolve to a current-Run Action")
            intent = bound_action.intent
            if (
                binding.scope != scope
                or binding.agent_id != intent.agent_id
                or binding.snapshot_id != intent.snapshot_id
                or binding.intent_fingerprint != intent.fingerprint
            ):
                raise ValueError("Approval binding does not match the immutable Action intent")
            if approval.requested_at < bound_action.created_at:
                raise ValueError("Approval request cannot precede its Action")

        for artifact in self.artifacts:
            if artifact.scope != scope:
                raise ValueError("bundled Artifacts must belong to the current Run scope")
            if (
                artifact.created_at < self.run.created_at
                or artifact.created_at > self.run.updated_at
            ):
                raise ValueError("Artifact creation time must fit within its Run")

        for reference in (*self.task.result_artifact_refs, *self.task.validation_artifact_refs):
            if (
                reference.scope.project_id != project_id
                or reference.scope.task_id != self.task.task_id
            ):
                raise ValueError("Task ArtifactReferences must share its Project and Task")
            if reference.scope.run_id == scope.run_id:
                artifact = artifacts_by_id.get(reference.artifact_id)
                if artifact is None or artifact.scope != reference.scope:
                    raise ValueError("current-Run Task ArtifactReferences must resolve locally")

        return self
