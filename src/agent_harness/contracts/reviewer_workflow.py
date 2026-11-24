"""Typed durable fact values and the round policy of the Developer to Reviewer/Tester workflow.

These values are data only. They carry the exact identities required by the approved workflow
contract (docs/M2_REVIEWER_WORKFLOW_PROPOSAL.md) but prove nothing about storage: a later
integration slice must verify each value against the Task journal, the Run history and the
verified artifact bytes before it feeds the pure transition function in
agent_harness.core.reviewer_workflow. Nothing here activates a Role or authorizes a dispatch.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts.common import ContractModel, OpaqueId, PositiveRevision
from agent_harness.contracts.execution import ArtifactReference, RunScope

MAX_REVIEW_ROUNDS: Final = 3
MAX_REWORK_RETURNS: Final = 2
WORKFLOW_VERSION: Final = 1

Sha256Hex = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
GitCommitId = Annotated[
    str, StringConstraints(strict=True, pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
]
RoundNumber = Annotated[int, Field(strict=True, ge=1, le=MAX_REVIEW_ROUNDS)]
FindingCount = Annotated[int, Field(strict=True, ge=0, le=1000)]

Verdict = Literal["APPROVE", "REJECT"]
UserDecision = Literal["APPROVED", "REJECTED"]
HaltKind = Literal["STOP", "CANCELLED"]
BoundaryReason = Literal[
    "REVIEWER_APPROVED",
    "ROUNDS_EXHAUSTED",
    "UNCHANGED_RESULT",
    "INVALID_REPORT",
]
VerdictOutcome = Literal["ENTER_USER_REVIEW", "RETURN_TO_DEVELOPER"]


class ReviewRoundPolicy(ContractModel):
    """The user-approved round limits (2026-11-10); the literals are not configurable."""

    max_review_rounds: Literal[3] = MAX_REVIEW_ROUNDS
    max_rework_returns: Literal[2] = MAX_REWORK_RETURNS

    @model_validator(mode="after")
    def validate_limits(self) -> ReviewRoundPolicy:
        if self.max_review_rounds != self.max_rework_returns + 1:
            raise ValueError("review rounds must be the initial review plus the rework returns")
        return self

    def verdict_outcome(self, verdict: Verdict, round_number: int) -> VerdictOutcome:
        """APPROVE and the final round's REJECT end automated work; an earlier REJECT returns."""
        if verdict == "APPROVE" or round_number >= self.max_review_rounds:
            return "ENTER_USER_REVIEW"
        return "RETURN_TO_DEVELOPER"

    def boundary_reason(self, verdict: Verdict, round_number: int) -> BoundaryReason | None:
        if self.verdict_outcome(verdict, round_number) == "RETURN_TO_DEVELOPER":
            return None
        return "REVIEWER_APPROVED" if verdict == "APPROVE" else "ROUNDS_EXHAUSTED"


class ResultRef(ContractModel):
    """Exact identity of one immutable Developer result: report artifact, digest, head commit."""

    artifact: ArtifactReference
    sha256: Sha256Hex = Field(repr=False)
    head_commit: GitCommitId


class StepEvidence(ContractModel):
    """Settlement of the Step that produced a fact; both flags must hold for any fact to count."""

    step_id: OpaqueId
    attempt_id: OpaqueId
    step_completed: bool
    all_attempts_terminal: bool

    @property
    def settled_successfully(self) -> bool:
        return self.step_completed and self.all_attempts_terminal


def _require_scope(scope: RunScope, *references: ArtifactReference) -> None:
    for reference in references:
        if reference.scope != scope:
            raise ValueError("artifact reference scope does not match the fact scope")


class DeveloperResultFact(ContractModel):
    """A Developer result (initial or rework) published by a settled Step."""

    fact_kind: Literal["DEVELOPER_RESULT"] = "DEVELOPER_RESULT"
    scope: RunScope
    result: ResultRef
    step: StepEvidence
    author_role: Literal["DEVELOPER", "REVIEWER_TESTER"]
    # A same-Role quota SWITCH can move the work to a successor Step; the handoff target Step
    # that opened the segment is then the origin. None means the producing Step is its own origin.
    origin_step_id: OpaqueId | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> DeveloperResultFact:
        _require_scope(self.scope, self.result.artifact)
        return self


class ReviewRequestFact(ContractModel):
    """The canonical review request artifact binding one round to one Developer result."""

    fact_kind: Literal["REVIEW_REQUEST"] = "REVIEW_REQUEST"
    scope: RunScope
    round_number: RoundNumber
    request_artifact: ArtifactReference
    request_sha256: Sha256Hex = Field(repr=False)
    task_input_sha256: Sha256Hex = Field(repr=False)
    result: ResultRef
    reviewer_role_id: OpaqueId
    reviewer_role_revision: PositiveRevision
    reviewer_agent_id: OpaqueId
    reviewer_agent_revision: PositiveRevision
    workflow_version: Literal[1] = WORKFLOW_VERSION

    @model_validator(mode="after")
    def validate_scope(self) -> ReviewRequestFact:
        _require_scope(self.scope, self.request_artifact, self.result.artifact)
        return self


class ReviewVerdictFact(ContractModel):
    """A validated, retained Reviewer/Tester verdict; it counts as one completed round."""

    fact_kind: Literal["REVIEW_VERDICT"] = "REVIEW_VERDICT"
    scope: RunScope
    round_number: RoundNumber
    verdict: Verdict
    report_artifact: ArtifactReference
    report_sha256: Sha256Hex = Field(repr=False)
    request_artifact: ArtifactReference
    request_sha256: Sha256Hex = Field(repr=False)
    result: ResultRef
    reviewer_role_revision: PositiveRevision
    actionable_finding_count: FindingCount
    step: StepEvidence

    @model_validator(mode="after")
    def validate_verdict(self) -> ReviewVerdictFact:
        _require_scope(
            self.scope, self.report_artifact, self.request_artifact, self.result.artifact
        )
        if self.verdict == "REJECT" and self.actionable_finding_count < 1:
            raise ValueError("a REJECT verdict requires at least one actionable finding")
        return self


class ReworkHandoffFact(ContractModel):
    """The durable Reviewer-to-Developer handoff after a REJECT with rounds remaining."""

    fact_kind: Literal["REWORK_HANDOFF"] = "REWORK_HANDOFF"
    scope: RunScope
    round_number: RoundNumber
    handoff_artifact: ArtifactReference
    handoff_sha256: Sha256Hex = Field(repr=False)
    verdict_report_artifact: ArtifactReference
    verdict_report_sha256: Sha256Hex = Field(repr=False)
    rejected_result: ResultRef
    source: StepEvidence
    target_agent_id: OpaqueId
    target_step_id: OpaqueId

    @model_validator(mode="after")
    def validate_scope(self) -> ReworkHandoffFact:
        _require_scope(
            self.scope,
            self.handoff_artifact,
            self.verdict_report_artifact,
            self.rejected_result.artifact,
        )
        return self


class InvalidReportFact(ContractModel):
    """A retained diagnostic for a malformed or mismatched report; never a verdict or a round."""

    fact_kind: Literal["INVALID_REPORT"] = "INVALID_REPORT"
    scope: RunScope
    round_number: RoundNumber
    diagnostic_artifact: ArtifactReference
    diagnostic_sha256: Sha256Hex = Field(repr=False)
    request_artifact: ArtifactReference
    request_sha256: Sha256Hex = Field(repr=False)
    result: ResultRef
    step: StepEvidence

    @model_validator(mode="after")
    def validate_scope(self) -> InvalidReportFact:
        _require_scope(
            self.scope, self.diagnostic_artifact, self.request_artifact, self.result.artifact
        )
        return self


class UserReviewFact(ContractModel):
    """The stored user review decision; the only fact that can authorize Task closure."""

    fact_kind: Literal["USER_REVIEW"] = "USER_REVIEW"
    scope: RunScope
    decision: UserDecision
    result: ResultRef

    @model_validator(mode="after")
    def validate_scope(self) -> UserReviewFact:
        _require_scope(self.scope, self.result.artifact)
        return self


class HaltFact(ContractModel):
    """A durable STOP or cancellation observation; neither counts a round."""

    fact_kind: Literal["HALT"] = "HALT"
    scope: RunScope
    halt_kind: HaltKind


WorkflowFact = Annotated[
    DeveloperResultFact
    | ReviewRequestFact
    | ReviewVerdictFact
    | ReworkHandoffFact
    | InvalidReportFact
    | UserReviewFact
    | HaltFact,
    Field(discriminator="fact_kind"),
]
