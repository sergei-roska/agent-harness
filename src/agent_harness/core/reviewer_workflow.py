"""Pure, unwired state model and legal transition function for the Reviewer/Tester workflow.

The state is the ordered tuple of accepted durable facts; every view (phase, round counts,
latest result) is derived from it, and a state is valid only if replaying its facts is legal.
There is no storage, graph, provider or Role activation here. A later integration slice must
verify each fact against the authoritative stores before calling apply_fact, and must rebuild a
state only from verified facts (never from a graph checkpoint).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Literal

from pydantic import model_validator

from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.reviewer_workflow import (
    MAX_REVIEW_ROUNDS,
    MAX_REWORK_RETURNS,
    BoundaryReason,
    DeveloperResultFact,
    HaltFact,
    InvalidReportFact,
    ResultRef,
    ReviewRequestFact,
    ReviewRoundPolicy,
    ReviewVerdictFact,
    ReworkHandoffFact,
    StepEvidence,
    UserReviewFact,
    WorkflowFact,
)

Phase = Literal[
    "AWAITING_DEVELOPER_RESULT",
    "AWAITING_REVIEW_REQUEST",
    "REVIEW_PENDING",
    "REWORK_HANDOFF_DUE",
    "REWORK_PENDING",
    "USER_REVIEW_BOUNDARY",
    "USER_REVIEWED",
]
Lifecycle = Literal["ACTIVE", "STOPPING", "CANCELLED"]
NextAction = Literal[
    "AWAIT_DEVELOPER_RESULT",
    "PUBLISH_REVIEW_REQUEST",
    "AWAIT_REVIEWER_VERDICT",
    "WRITE_REWORK_HANDOFF",
    "AWAIT_DEVELOPER_REWORK",
    "ENTER_USER_REVIEW",
    "CLOSE_TASK",
    "NONE",
]
ClosureOutcome = Literal["COMPLETED", "FAILED"]

_POLICY: Final = ReviewRoundPolicy()
_DISPATCH_ACTIONS: Final[frozenset[NextAction]] = frozenset(
    {
        "AWAIT_DEVELOPER_RESULT",
        "PUBLISH_REVIEW_REQUEST",
        "AWAIT_REVIEWER_VERDICT",
        "WRITE_REWORK_HANDOFF",
        "AWAIT_DEVELOPER_REWORK",
    }
)
_PHASE_ACTION: Final[dict[Phase, NextAction]] = {
    "AWAITING_DEVELOPER_RESULT": "AWAIT_DEVELOPER_RESULT",
    "AWAITING_REVIEW_REQUEST": "PUBLISH_REVIEW_REQUEST",
    "REVIEW_PENDING": "AWAIT_REVIEWER_VERDICT",
    "REWORK_HANDOFF_DUE": "WRITE_REWORK_HANDOFF",
    "REWORK_PENDING": "AWAIT_DEVELOPER_REWORK",
    "USER_REVIEW_BOUNDARY": "ENTER_USER_REVIEW",
    "USER_REVIEWED": "CLOSE_TASK",
}


class WorkflowError(ValueError):
    """Base of every refusal; a ValueError so state validation wraps it consistently."""


class IllegalTransitionError(WorkflowError):
    """The fact is not legal in the current state."""


class ContradictoryEvidenceError(IllegalTransitionError):
    """Durable identities contradict each other; slice 3 maps this to RECOVERING, not a retry."""


class FactConflictError(WorkflowError):
    """A different fact already occupies the same durable identity slot."""


@dataclass
class _View:
    """Mutable fold of the facts; private to this module."""

    phase: Phase = "AWAITING_DEVELOPER_RESULT"
    results: list[DeveloperResultFact] = field(default_factory=list)
    requests: dict[int, ReviewRequestFact] = field(default_factory=dict)
    verdicts: dict[int, ReviewVerdictFact] = field(default_factory=dict)
    handoffs: dict[int, ReworkHandoffFact] = field(default_factory=dict)
    invalid_report: InvalidReportFact | None = None
    user_review: UserReviewFact | None = None
    stop: HaltFact | None = None
    cancel: HaltFact | None = None
    boundary_reason: BoundaryReason | None = None
    steps: dict[str, str] = field(default_factory=dict)
    attempts: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def latest_result(self) -> ResultRef:
        return self.results[-1].result

    @property
    def current_round(self) -> int:
        return len(self.requests)


def _slot(fact: WorkflowFact) -> tuple[str, object]:
    """Durable identity slot: a different fact in the same slot is a conflict, not a transition."""
    if isinstance(fact, DeveloperResultFact):
        return (fact.fact_kind, fact.step.step_id)
    if isinstance(fact, (ReviewRequestFact, ReviewVerdictFact, ReworkHandoffFact)):
        return (fact.fact_kind, fact.round_number)
    if isinstance(fact, HaltFact):
        return (fact.fact_kind, fact.halt_kind)
    return (fact.fact_kind, 0)


def _illegal(message: str) -> IllegalTransitionError:
    return IllegalTransitionError(message)


def _contradiction(message: str) -> ContradictoryEvidenceError:
    return ContradictoryEvidenceError(message)


def _claim_step(view: _View, step: StepEvidence, owner: str) -> None:
    """A Step or Attempt identity belongs to exactly one Role side for the whole workflow."""
    for registry, identity in ((view.steps, step.step_id), (view.attempts, step.attempt_id)):
        if registry.setdefault(identity, owner) != owner:
            raise _contradiction(
                "a Step or Attempt identity is shared by the Developer and Reviewer"
            )


def _claim_artifact(view: _View, artifact_id: str, kind: str, sha256: str) -> None:
    """One artifact ID names one kind and one byte digest across the whole workflow."""
    if view.artifacts.setdefault(artifact_id, (kind, sha256)) != (kind, sha256):
        raise _contradiction("an artifact identity is reused for a different kind or content")


def _require_settled(step: StepEvidence, label: str) -> None:
    if not step.settled_successfully:
        raise _illegal(f"{label} requires a COMPLETED Step with every Attempt terminal")


def _require_phase(view: _View, phase: Phase, label: str) -> None:
    if view.phase != phase:
        raise _illegal(f"{label} is not legal in phase {view.phase}")


def _apply(view: _View, fact: WorkflowFact) -> None:
    """Apply one new fact to the view or raise; replay and slot conflicts are handled earlier."""
    if view.cancel is not None:
        raise _illegal("the workflow is cancelled and accepts no further facts")
    if view.phase == "USER_REVIEWED" and not (
        isinstance(fact, HaltFact) and fact.halt_kind == "STOP"
    ):
        raise _illegal("the user review is stored and the workflow accepts no further facts")
    if isinstance(fact, HaltFact):
        if fact.halt_kind == "CANCELLED":
            view.cancel = fact
        else:
            view.stop = fact
        return
    if view.stop is not None and isinstance(fact, (ReviewRequestFact, ReworkHandoffFact)):
        raise _illegal("a stopping workflow cannot authorize another dispatch")
    if isinstance(fact, DeveloperResultFact):
        _apply_developer_result(view, fact)
    elif isinstance(fact, ReviewRequestFact):
        _apply_request(view, fact)
    elif isinstance(fact, ReviewVerdictFact):
        _apply_verdict(view, fact)
    elif isinstance(fact, ReworkHandoffFact):
        _apply_handoff(view, fact)
    elif isinstance(fact, InvalidReportFact):
        _apply_invalid_report(view, fact)
    else:
        _apply_user_review(view, fact)


def _apply_developer_result(view: _View, fact: DeveloperResultFact) -> None:
    if fact.author_role != "DEVELOPER":
        raise _illegal("only the Developer can publish a result; the Reviewer/Tester cannot")
    _require_settled(fact.step, "a Developer result")
    if view.phase == "AWAITING_DEVELOPER_RESULT":
        _claim_step(view, fact.step, "DEVELOPER")
        _claim_artifact(view, fact.result.artifact.artifact_id, "RESULT", fact.result.sha256)
        view.results.append(fact)
        view.phase = "AWAITING_REVIEW_REQUEST"
        return
    _require_phase(view, "REWORK_PENDING", "a Developer result")
    target = view.handoffs[len(view.handoffs)].target_step_id
    if (fact.origin_step_id or fact.step.step_id) != target:
        raise _illegal("the rework result does not come from the handoff target Step")
    _claim_step(view, fact.step, "DEVELOPER")
    unchanged = False
    for prior in view.results:
        prior_ref = prior.result
        if prior_ref.artifact == fact.result.artifact and (
            prior_ref.sha256 != fact.result.sha256
            or prior_ref.head_commit != fact.result.head_commit
        ):
            raise _contradiction("the result artifact identity was reused for different content")
        same_commit = prior_ref.head_commit == fact.result.head_commit
        if prior_ref.sha256 == fact.result.sha256 and not same_commit:
            raise _contradiction("the result digest matches an earlier result with another commit")
        # The digest covers the report text too, so an equal commit is unchanged whatever it is.
        unchanged = unchanged or same_commit
    _claim_artifact(view, fact.result.artifact.artifact_id, "RESULT", fact.result.sha256)
    view.results.append(fact)
    if unchanged:
        view.phase = "USER_REVIEW_BOUNDARY"
        view.boundary_reason = "UNCHANGED_RESULT"
    else:
        view.phase = "AWAITING_REVIEW_REQUEST"


def _apply_request(view: _View, fact: ReviewRequestFact) -> None:
    _require_phase(view, "AWAITING_REVIEW_REQUEST", "a review request")
    if len(view.verdicts) >= MAX_REVIEW_ROUNDS:
        raise _illegal("a review round beyond the third is not allowed")
    if fact.round_number != len(view.verdicts) + 1:
        raise _illegal("the review request round is not the next round")
    if fact.result != view.latest_result:
        raise _illegal("the review request does not bind the latest Developer result")
    first = view.requests.get(1)
    if first is not None and (
        (
            fact.reviewer_role_id,
            fact.reviewer_role_revision,
            fact.reviewer_agent_id,
            fact.reviewer_agent_revision,
            fact.task_input_sha256,
            fact.workflow_version,
        )
        != (
            first.reviewer_role_id,
            first.reviewer_role_revision,
            first.reviewer_agent_id,
            first.reviewer_agent_revision,
            first.task_input_sha256,
            first.workflow_version,
        )
    ):
        raise _contradiction("the request changes the Role, Agent, input or version of round 1")
    _claim_artifact(view, fact.request_artifact.artifact_id, "REQUEST", fact.request_sha256)
    view.requests[fact.round_number] = fact
    view.phase = "REVIEW_PENDING"


def _pending_request(view: _View, round_number: int, label: str) -> ReviewRequestFact:
    _require_phase(view, "REVIEW_PENDING", label)
    request = view.requests.get(round_number)
    if request is None or round_number != view.current_round:
        raise _illegal(f"{label} does not belong to the pending review round")
    return request


def _apply_verdict(view: _View, fact: ReviewVerdictFact) -> None:
    request = _pending_request(view, fact.round_number, "a verdict")
    if (
        fact.request_artifact != request.request_artifact
        or fact.request_sha256 != request.request_sha256
        or fact.result != request.result
        or fact.reviewer_role_revision != request.reviewer_role_revision
    ):
        raise _illegal("the verdict does not bind the pending request and Developer result")
    _require_settled(fact.step, "a verdict")
    _claim_step(view, fact.step, "REVIEWER")
    _claim_artifact(view, fact.report_artifact.artifact_id, "REPORT", fact.report_sha256)
    view.verdicts[fact.round_number] = fact
    reason = _POLICY.boundary_reason(fact.verdict, fact.round_number)
    if reason is None:
        view.phase = "REWORK_HANDOFF_DUE"
    else:
        view.phase = "USER_REVIEW_BOUNDARY"
        view.boundary_reason = reason


def _apply_handoff(view: _View, fact: ReworkHandoffFact) -> None:
    _require_phase(view, "REWORK_HANDOFF_DUE", "a rework handoff")
    if len(view.handoffs) >= MAX_REWORK_RETURNS:
        raise _illegal("a third Developer rework return is not allowed")
    verdict = view.verdicts.get(fact.round_number)
    if verdict is None or fact.round_number != len(view.verdicts) or verdict.verdict != "REJECT":
        raise _illegal("a rework handoff requires the REJECT verdict of the latest round")
    if (
        fact.verdict_report_artifact != verdict.report_artifact
        or fact.verdict_report_sha256 != verdict.report_sha256
        or fact.rejected_result != verdict.result
        or fact.rejected_result != view.latest_result
        or fact.source.step_id != verdict.step.step_id
    ):
        raise _illegal("the rework handoff does not bind the REJECT report and result")
    _require_settled(fact.source, "a rework handoff source")
    if fact.target_step_id in view.steps:
        raise _contradiction("the handoff target Step identity is already used")
    view.steps[fact.target_step_id] = "DEVELOPER"
    _claim_artifact(view, fact.handoff_artifact.artifact_id, "HANDOFF", fact.handoff_sha256)
    view.handoffs[fact.round_number] = fact
    view.phase = "REWORK_PENDING"


def _apply_invalid_report(view: _View, fact: InvalidReportFact) -> None:
    request = _pending_request(view, fact.round_number, "an invalid report diagnostic")
    if (
        fact.request_artifact != request.request_artifact
        or fact.request_sha256 != request.request_sha256
        or fact.result != request.result
    ):
        raise _illegal("the diagnostic does not bind the pending request and Developer result")
    _require_settled(fact.step, "an invalid report diagnostic")
    _claim_step(view, fact.step, "REVIEWER")
    _claim_artifact(
        view, fact.diagnostic_artifact.artifact_id, "DIAGNOSTIC", fact.diagnostic_sha256
    )
    view.invalid_report = fact
    view.phase = "USER_REVIEW_BOUNDARY"
    view.boundary_reason = "INVALID_REPORT"


def _apply_user_review(view: _View, fact: UserReviewFact) -> None:
    _require_phase(view, "USER_REVIEW_BOUNDARY", "a user review")
    if fact.result != view.latest_result:
        raise _illegal("the user review does not bind the latest Developer result")
    view.user_review = fact
    view.phase = "USER_REVIEWED"


def _fold(scope: RunScope, facts: tuple[WorkflowFact, ...]) -> _View:
    view = _View()
    seen: set[tuple[str, object]] = set()
    for fact in facts:
        if fact.scope != scope:
            raise FactConflictError("a fact scope does not match the workflow scope")
        slot = _slot(fact)
        if slot in seen:
            raise FactConflictError("two facts occupy the same durable identity slot")
        seen.add(slot)
        _apply(view, fact)
    return view


class WorkflowState(ContractModel):
    """Immutable event-sourced workflow state; valid only if its facts replay legally."""

    scope: RunScope
    facts: tuple[WorkflowFact, ...] = ()

    @model_validator(mode="after")
    def validate_replay(self) -> WorkflowState:
        _fold(self.scope, self.facts)
        return self

    @classmethod
    def initial(cls, scope: RunScope) -> WorkflowState:
        return cls(scope=scope)

    def _view(self) -> _View:
        return _fold(self.scope, self.facts)

    @property
    def phase(self) -> Phase:
        return self._view().phase

    @property
    def lifecycle(self) -> Lifecycle:
        view = self._view()
        if view.cancel is not None:
            return "CANCELLED"
        return "STOPPING" if view.stop is not None else "ACTIVE"

    @property
    def completed_rounds(self) -> int:
        return len(self._view().verdicts)

    @property
    def rework_returns(self) -> int:
        return len(self._view().handoffs)

    @property
    def boundary_reason(self) -> BoundaryReason | None:
        return self._view().boundary_reason

    @property
    def latest_result(self) -> ResultRef | None:
        view = self._view()
        return view.latest_result if view.results else None

    @property
    def user_review(self) -> UserReviewFact | None:
        return self._view().user_review

    @property
    def next_action(self) -> NextAction:
        """What the integration may do next; dispatching actions vanish once STOP or cancel."""
        view = self._view()
        if view.cancel is not None:
            return "NONE"
        action = _PHASE_ACTION[view.phase]
        if view.stop is not None and action in _DISPATCH_ACTIONS:
            return "NONE"
        return action


class TransitionResult(ContractModel):
    state: WorkflowState
    replayed: bool


def apply_fact(state: WorkflowState, fact: WorkflowFact) -> TransitionResult:
    """Apply one verified durable fact.

    An exact replay of an already accepted fact returns the unchanged state. A different fact in
    the same identity slot raises FactConflictError; any other illegal fact raises
    IllegalTransitionError. The input state is never modified.
    """
    if fact.scope != state.scope:
        raise FactConflictError("the fact scope does not match the workflow scope")
    slot = _slot(fact)
    for existing in state.facts:
        if _slot(existing) == slot:
            if existing == fact:
                return TransitionResult(state=state, replayed=True)
            raise FactConflictError("a different fact already occupies this identity slot")
    view = state._view()
    _apply(view, fact)
    return TransitionResult(
        state=WorkflowState(scope=state.scope, facts=(*state.facts, fact)), replayed=False
    )


def authorize_closure(state: WorkflowState) -> ClosureOutcome:
    """Closure needs the stored user review; a Reviewer/Tester verdict never authorizes it."""
    review = state.user_review
    if review is None:
        raise _illegal("Task closure requires the stored user review")
    return "COMPLETED" if review.decision == "APPROVED" else "FAILED"
