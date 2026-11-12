"""Offline tests for the pure Reviewer/Tester workflow round model (M2-W2 slice 1)."""

import random

import pytest
from pydantic import ValidationError

from agent_harness.contracts.execution import ArtifactReference, RunScope
from agent_harness.contracts.reviewer_workflow import (
    MAX_REVIEW_ROUNDS,
    MAX_REWORK_RETURNS,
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
from agent_harness.core.reviewer_workflow import (
    ContradictoryEvidenceError,
    FactConflictError,
    IllegalTransitionError,
    WorkflowError,
    WorkflowState,
    apply_fact,
    authorize_closure,
)

SCOPE = RunScope(project_id="project.a", task_id="task.a", run_id="run.a")


def digest(label: str) -> str:
    return (label.encode().hex() * 64)[:64]


def commit(index: int) -> str:
    return f"{index:040x}"


def aref(artifact_id: str, scope: RunScope = SCOPE) -> ArtifactReference:
    return ArtifactReference(artifact_id=artifact_id, scope=scope)


def result(index: int) -> ResultRef:
    return ResultRef(
        artifact=aref(f"result.{index}"), sha256=digest(f"r{index}"), head_commit=commit(index + 1)
    )


def step(name: str, *, ok: bool = True) -> StepEvidence:
    return StepEvidence(
        step_id=f"step.{name}", attempt_id=f"attempt.{name}", step_completed=ok,
        all_attempts_terminal=ok,
    )  # fmt: skip


def dev_result(
    index: int, *, author: str = "DEVELOPER", ok: bool = True, scope: RunScope = SCOPE
) -> DeveloperResultFact:
    return DeveloperResultFact(
        scope=scope,
        result=result(index).model_copy(update={"artifact": aref(f"result.{index}", scope)}),
        step=step(f"dev{index}", ok=ok),
        author_role=author,  # type: ignore[arg-type]
    )


def same_result(source: int, label: str, rework: int) -> DeveloperResultFact:
    """The handoff target Step of rework `rework` republishes an earlier result's commit."""
    return DeveloperResultFact(
        scope=SCOPE,
        result=result(source).model_copy(update={"artifact": aref(f"result.{label}")}),
        step=step(f"dev{rework}"),
        author_role="DEVELOPER",
    )


def request(round_number: int, result_index: int | None = None) -> ReviewRequestFact:
    return ReviewRequestFact(
        scope=SCOPE,
        round_number=round_number,
        request_artifact=aref(f"request.{round_number}"),
        request_sha256=digest(f"q{round_number}"),
        task_input_sha256=digest("input"),
        result=result(round_number - 1 if result_index is None else result_index),
        reviewer_role_id="role.reviewer_tester",
        reviewer_role_revision=1,
        reviewer_agent_id="agent.reviewer",
        reviewer_agent_revision=1,
    )


def verdict(
    round_number: int, kind: str = "REJECT", result_index: int | None = None, findings: int = 1
) -> ReviewVerdictFact:
    base = request(round_number, result_index)
    return ReviewVerdictFact(
        scope=SCOPE,
        round_number=round_number,
        verdict=kind,  # type: ignore[arg-type]
        report_artifact=aref(f"report.{round_number}"),
        report_sha256=digest(f"p{round_number}"),
        request_artifact=base.request_artifact,
        request_sha256=base.request_sha256,
        result=base.result,
        reviewer_role_revision=1,
        actionable_finding_count=findings if kind == "REJECT" else 0,
        step=step(f"rev{round_number}"),
    )


def handoff(round_number: int) -> ReworkHandoffFact:
    reviewed = verdict(round_number)
    return ReworkHandoffFact(
        scope=SCOPE,
        round_number=round_number,
        handoff_artifact=aref(f"handoff.{round_number}"),
        handoff_sha256=digest(f"h{round_number}"),
        verdict_report_artifact=reviewed.report_artifact,
        verdict_report_sha256=reviewed.report_sha256,
        rejected_result=reviewed.result,
        source=reviewed.step,
        target_agent_id="agent.developer",
        target_step_id=f"step.dev{round_number}",
    )


def invalid(round_number: int, *, ok: bool = True) -> InvalidReportFact:
    base = request(round_number)
    return InvalidReportFact(
        scope=SCOPE,
        round_number=round_number,
        diagnostic_artifact=aref(f"diagnostic.{round_number}"),
        diagnostic_sha256=digest("d"),
        request_artifact=base.request_artifact,
        request_sha256=base.request_sha256,
        result=base.result,
        step=step(f"rev{round_number}", ok=ok),
    )


def user_review(decision: str = "APPROVED", result_index: int = 0) -> UserReviewFact:
    return UserReviewFact(
        scope=SCOPE,
        decision=decision,  # type: ignore[arg-type]
        result=result(result_index),
    )


def halt(kind: str) -> HaltFact:
    return HaltFact(scope=SCOPE, halt_kind=kind)  # type: ignore[arg-type]


def build(*facts: WorkflowFact) -> WorkflowState:
    state = WorkflowState.initial(SCOPE)
    for fact in facts:
        state = apply_fact(state, fact).state
    return state


def reject_path(rounds: int) -> list[WorkflowFact]:
    """Facts for `rounds` completed REJECT rounds with every rework returned and changed."""
    facts: list[WorkflowFact] = [dev_result(0)]
    for round_number in range(1, rounds + 1):
        facts += [request(round_number), verdict(round_number)]
        if round_number < MAX_REVIEW_ROUNDS:
            facts += [handoff(round_number), dev_result(round_number)]
    return facts


def test_policy_is_the_approved_fixed_limits() -> None:
    policy = ReviewRoundPolicy()
    assert (policy.max_review_rounds, policy.max_rework_returns) == (3, 2)
    assert MAX_REVIEW_ROUNDS == MAX_REWORK_RETURNS + 1
    with pytest.raises(ValidationError):
        ReviewRoundPolicy(max_review_rounds=4, max_rework_returns=3)  # type: ignore[arg-type]
    table = [
        ("APPROVE", 1, "ENTER_USER_REVIEW", "REVIEWER_APPROVED"),
        ("REJECT", 1, "RETURN_TO_DEVELOPER", None),
        ("REJECT", 2, "RETURN_TO_DEVELOPER", None),
        ("REJECT", 3, "ENTER_USER_REVIEW", "ROUNDS_EXHAUSTED"),
        ("APPROVE", 3, "ENTER_USER_REVIEW", "REVIEWER_APPROVED"),
    ]
    for kind, round_number, outcome, reason in table:
        assert policy.verdict_outcome(kind, round_number) == outcome  # type: ignore[arg-type]
        assert policy.boundary_reason(kind, round_number) == reason  # type: ignore[arg-type]


def test_initial_state_awaits_the_first_developer_result() -> None:
    state = WorkflowState.initial(SCOPE)
    assert (state.phase, state.lifecycle, state.next_action) == (
        "AWAITING_DEVELOPER_RESULT", "ACTIVE", "AWAIT_DEVELOPER_RESULT",
    )  # fmt: skip
    assert state.completed_rounds == 0 and state.latest_result is None


def test_legal_sequence_phases_and_next_actions() -> None:
    steps: list[tuple[WorkflowFact, str, str]] = [
        (dev_result(0), "AWAITING_REVIEW_REQUEST", "PUBLISH_REVIEW_REQUEST"),
        (request(1), "REVIEW_PENDING", "AWAIT_REVIEWER_VERDICT"),
        (verdict(1), "REWORK_HANDOFF_DUE", "WRITE_REWORK_HANDOFF"),
        (handoff(1), "REWORK_PENDING", "AWAIT_DEVELOPER_REWORK"),
        (dev_result(1), "AWAITING_REVIEW_REQUEST", "PUBLISH_REVIEW_REQUEST"),
        (request(2), "REVIEW_PENDING", "AWAIT_REVIEWER_VERDICT"),
        (verdict(2, "APPROVE"), "USER_REVIEW_BOUNDARY", "ENTER_USER_REVIEW"),
        (user_review("APPROVED", 1), "USER_REVIEWED", "CLOSE_TASK"),
    ]
    state = WorkflowState.initial(SCOPE)
    for fact, phase, action in steps:
        outcome = apply_fact(state, fact)
        assert outcome.replayed is False
        state = outcome.state
        assert (state.phase, state.next_action) == (phase, action)
    assert authorize_closure(state) == "COMPLETED"


def test_every_rework_decision_is_bounded_by_the_round_table() -> None:
    approved = build(dev_result(0), request(1), verdict(1, "APPROVE"))
    assert approved.boundary_reason == "REVIEWER_APPROVED" and approved.rework_returns == 0
    third = build(*reject_path(3))
    assert (third.phase, third.boundary_reason) == ("USER_REVIEW_BOUNDARY", "ROUNDS_EXHAUSTED")
    assert (third.completed_rounds, third.rework_returns) == (3, 2)
    assert third.latest_result == result(2)
    assert third.next_action == "ENTER_USER_REVIEW"


ILLEGAL_CASES: list[tuple[str, list[WorkflowFact], WorkflowFact, str]] = [
    ("verdict before any request", [dev_result(0)], verdict(1), "not legal in phase"),
    ("verdict before any result", [], verdict(1), "not legal in phase"),
    ("request before a result", [], request(1), "not legal in phase"),
    ("request with a pending request", [dev_result(0), request(1)], request(2), "not legal"),
    (
        "request for the wrong round",
        [dev_result(0)],
        request(2, 0),
        "not the next round",
    ),
    (
        "request binding another result",
        [dev_result(0)],
        request(1, 5),
        "latest Developer result",
    ),
    (
        "verdict for another round",
        [dev_result(0), request(1)],
        verdict(2, "REJECT", 0),
        "pending review round",
    ),
    (
        "verdict bound to another result",
        [dev_result(0), request(1)],
        verdict(1, "REJECT", 5),
        "does not bind",
    ),
    (
        "verdict from a failed Reviewer step",
        [dev_result(0), request(1)],
        verdict(1).model_copy(update={"step": step("rev1", ok=False)}),
        "COMPLETED Step",
    ),
    (
        "handoff without a verdict",
        [dev_result(0), request(1)],
        handoff(1),
        "not legal in phase",
    ),
    (
        "handoff after the APPROVE verdict",
        [dev_result(0), request(1), verdict(1, "APPROVE")],
        handoff(1),
        "not legal in phase",
    ),
    (
        "third rework return after the exhausting REJECT",
        reject_path(3),
        handoff(3),
        "not legal in phase",
    ),
    (
        "another review request after the APPROVE boundary",
        [dev_result(0), request(1), verdict(1, "APPROVE")],
        request(2, 0),
        "not legal in phase",
    ),
    (
        "handoff binding another report",
        [dev_result(0), request(1), verdict(1)],
        handoff(1).model_copy(update={"verdict_report_sha256": digest("zz")}),
        "does not bind",
    ),
    (
        "diagnostic without a pending request",
        [dev_result(0)],
        invalid(1),
        "not legal in phase",
    ),
    (
        "diagnostic from a failed Step",
        [dev_result(0), request(1)],
        invalid(1, ok=False),
        "COMPLETED Step",
    ),
    (
        "Reviewer/Tester writing a result",
        [dev_result(0), request(1), verdict(1), handoff(1)],
        dev_result(1, author="REVIEWER_TESTER"),
        "cannot",
    ),
    (
        "Reviewer/Tester writing the initial result",
        [],
        dev_result(0, author="REVIEWER_TESTER"),
        "cannot",
    ),
    ("Developer result from an unsettled Step", [], dev_result(0, ok=False), "COMPLETED Step"),
    (
        "second Developer result without rework",
        [dev_result(0)],
        dev_result(1),
        "not legal in phase",
    ),
    (
        "user review without a boundary",
        [dev_result(0), request(1)],
        user_review(),
        "not legal in phase",
    ),
    (
        "user review after an internal APPROVE bound to another result",
        [dev_result(0), request(1), verdict(1, "APPROVE")],
        user_review("APPROVED", 4),
        "latest Developer result",
    ),
    (
        "fact after the user review",
        [dev_result(0), request(1), verdict(1, "APPROVE"), user_review()],
        halt("CANCELLED"),
        "no further facts",
    ),
]


@pytest.mark.parametrize(("name", "setup", "fact", "message"), ILLEGAL_CASES)
def test_illegal_transitions_are_refused_without_changing_state(
    name: str, setup: list[WorkflowFact], fact: WorkflowFact, message: str
) -> None:
    state = build(*setup)
    before = state.model_dump()
    with pytest.raises(IllegalTransitionError, match=message):
        apply_fact(state, fact)
    assert state.model_dump() == before, name


def test_fourth_round_is_unrepresentable_and_unreachable() -> None:
    with pytest.raises(ValidationError):
        request(4)
    with pytest.raises(ValidationError):
        ReviewVerdictFact.model_validate(
            verdict(1).model_dump() | {"round_number": 4}
        )  # round above the maximum


def test_reject_verdict_needs_an_actionable_finding() -> None:
    with pytest.raises(ValidationError, match="actionable finding"):
        verdict(1, "REJECT", findings=0)


def test_embedded_artifact_scope_must_match_the_fact_scope() -> None:
    other = RunScope(project_id="project.a", task_id="task.a", run_id="run.other")
    with pytest.raises(ValidationError, match="scope"):
        DeveloperResultFact(
            scope=SCOPE,
            result=ResultRef(
                artifact=aref("result.0", other), sha256=digest("r0"), head_commit=commit(1)
            ),
            step=step("dev0"),
            author_role="DEVELOPER",
        )
    foreign = dev_result(0, scope=other)
    with pytest.raises(FactConflictError):
        apply_fact(WorkflowState.initial(SCOPE), foreign)


def test_unchanged_result_after_reject_enters_user_review_without_another_round() -> None:
    state = build(dev_result(0), request(1), verdict(1), handoff(1))
    same = same_result(0, "same", 1)
    final = apply_fact(state, same).state
    assert (final.phase, final.boundary_reason) == ("USER_REVIEW_BOUNDARY", "UNCHANGED_RESULT")
    assert final.completed_rounds == 1 and final.latest_result == same.result
    with pytest.raises(IllegalTransitionError, match="not legal in phase"):
        apply_fact(final, request(2, 0))


def test_same_commit_with_a_different_digest_is_the_unchanged_boundary() -> None:
    """The digest covers the report text, so an equal commit is the normal no-code-change case."""
    state = build(dev_result(0), request(1), verdict(1), handoff(1))
    fact = dev_result(1).model_copy(
        update={"result": result(1).model_copy(update={"head_commit": result(0).head_commit})}
    )
    final = apply_fact(state, fact).state
    assert (final.phase, final.boundary_reason) == ("USER_REVIEW_BOUNDARY", "UNCHANGED_RESULT")
    assert final.latest_result == fact.result and final.completed_rounds == 1
    assert final.next_action == "ENTER_USER_REVIEW"
    assert apply_fact(final, user_review("REJECTED", 0).model_copy(update={"result": fact.result}))


def test_equal_digest_with_a_different_commit_is_contradictory() -> None:
    state = build(dev_result(0), request(1), verdict(1), handoff(1))
    fact = dev_result(1).model_copy(
        update={"result": result(1).model_copy(update={"sha256": digest("r0")})}
    )
    with pytest.raises(ContradictoryEvidenceError, match="digest matches"):
        apply_fact(state, fact)


def test_reusing_an_artifact_id_for_new_content_is_refused() -> None:
    state = build(dev_result(0), request(1), verdict(1), handoff(1))
    clash = dev_result(1).model_copy(
        update={"result": result(1).model_copy(update={"artifact": aref("result.0")})}
    )
    with pytest.raises(ContradictoryEvidenceError, match="artifact identity was reused"):
        apply_fact(state, clash)


def test_reverting_to_an_earlier_reviewed_result_is_unchanged() -> None:
    state = build(*reject_path(2)[:-1])  # the second REJECT is handed back, no result yet
    revert = DeveloperResultFact(
        scope=SCOPE, result=result(0), step=step("dev2"), author_role="DEVELOPER"
    )
    # reverting to a result that was already reviewed must not buy another review round
    assert apply_fact(state, revert).state.boundary_reason == "UNCHANGED_RESULT"


def test_invalid_report_enters_user_review_without_counting_a_round() -> None:
    state = build(dev_result(0), request(1), invalid(1))
    assert (state.phase, state.boundary_reason) == ("USER_REVIEW_BOUNDARY", "INVALID_REPORT")
    assert state.completed_rounds == 0
    with pytest.raises(IllegalTransitionError):
        apply_fact(state, verdict(1))
    # a malformed report is never an internal verdict, and user review stays mandatory
    with pytest.raises(IllegalTransitionError, match="stored user review"):
        authorize_closure(state)
    assert authorize_closure(apply_fact(state, user_review()).state) == "COMPLETED"


def test_invalid_report_after_a_rework_round_binds_the_current_result() -> None:
    facts = [*reject_path(1), request(2)]
    state = build(*facts, invalid(2))
    assert state.completed_rounds == 1 and state.latest_result == result(1)
    assert state.rework_returns == 1


@pytest.mark.parametrize(
    "setup",
    [
        [dev_result(0), request(1), verdict(1, "APPROVE")],
        reject_path(3),
        [dev_result(0), request(1), invalid(1)],
        [*reject_path(1)[:-1], same_result(0, "same", 1)],
    ],
)
def test_user_review_completes_only_from_the_boundary_with_a_stored_decision(
    setup: list[WorkflowFact],
) -> None:
    state = build(*setup)
    assert state.phase == "USER_REVIEW_BOUNDARY"
    with pytest.raises(IllegalTransitionError, match="stored user review"):
        authorize_closure(state)
    latest = state.latest_result
    assert latest is not None
    approved = apply_fact(
        state, UserReviewFact(scope=SCOPE, decision="APPROVED", result=latest)
    ).state
    rejected = apply_fact(
        state, UserReviewFact(scope=SCOPE, decision="REJECTED", result=latest)
    ).state
    assert authorize_closure(approved) == "COMPLETED"
    assert authorize_closure(rejected) == "FAILED"
    assert approved.next_action == "CLOSE_TASK"


def test_no_closure_during_the_internal_sequence() -> None:
    for facts in ([], [dev_result(0)], [dev_result(0), request(1)], reject_path(2)):
        with pytest.raises(IllegalTransitionError, match="stored user review"):
            authorize_closure(build(*facts))


def test_exact_replay_is_idempotent_for_every_fact_kind() -> None:
    facts = reject_path(3) + [user_review("REJECTED", 2)]
    state = WorkflowState.initial(SCOPE)
    for fact in facts:
        state = apply_fact(state, fact).state
    for fact in facts:
        replay = apply_fact(state, fact)
        assert replay.replayed is True
        assert replay.state == state
    assert len(state.facts) == len(facts)


def test_exact_replay_of_invalid_report_and_halts() -> None:
    state = build(dev_result(0), request(1), invalid(1), halt("STOP"))
    for fact in (invalid(1), halt("STOP"), dev_result(0), request(1)):
        outcome = apply_fact(state, fact)
        assert outcome.replayed and outcome.state == state


def test_changed_fact_for_an_occupied_slot_is_a_conflict() -> None:
    base = reject_path(3)
    cases: list[tuple[list[WorkflowFact], WorkflowFact]] = [
        (base[:1], dev_result(5).model_copy(update={"step": step("dev0")})),
        (base[:2], request(1).model_copy(update={"request_sha256": digest("zz")})),
        (base[:3], verdict(1, "APPROVE")),
        (base[:3], verdict(1).model_copy(update={"report_sha256": digest("zz")})),
        (base[:4], handoff(1).model_copy(update={"target_step_id": "step.other"})),
        ([*base[:2], invalid(1)], invalid(1).model_copy(update={"diagnostic_sha256": digest("z")})),
        (base, request(3, 2).model_copy(update={"request_sha256": digest("zz")})),
        (base, verdict(3, "APPROVE", 2)),
    ]
    for setup, changed in cases:
        state = build(*setup)
        with pytest.raises(FactConflictError):
            apply_fact(state, changed)


def test_changed_user_review_for_the_same_slot_is_a_conflict() -> None:
    state = build(dev_result(0), request(1), verdict(1, "APPROVE"), user_review("APPROVED"))
    with pytest.raises(FactConflictError):
        apply_fact(state, user_review("REJECTED"))
    assert apply_fact(state, user_review("APPROVED")).replayed is True


def test_cancellation_is_terminal_and_never_counts_a_round() -> None:
    state = build(dev_result(0), request(1), halt("CANCELLED"))
    assert (state.lifecycle, state.next_action, state.completed_rounds) == ("CANCELLED", "NONE", 0)
    for fact in (verdict(1), invalid(1), halt("STOP"), request(2, 0)):
        with pytest.raises(IllegalTransitionError, match="cancelled"):
            apply_fact(state, fact)
    assert apply_fact(state, dev_result(0)).replayed is True
    assert apply_fact(state, halt("CANCELLED")).replayed is True
    with pytest.raises(IllegalTransitionError, match="stored user review"):
        authorize_closure(state)


def test_cancellation_at_the_user_review_boundary_does_not_need_a_review_fact() -> None:
    state = build(dev_result(0), request(1), verdict(1, "APPROVE"), halt("CANCELLED"))
    assert state.lifecycle == "CANCELLED" and state.next_action == "NONE"
    with pytest.raises(IllegalTransitionError, match="cancelled"):
        apply_fact(state, user_review())


def test_stop_after_the_stored_user_review_is_a_recorded_drain_signal() -> None:
    state = build(dev_result(0), request(1), verdict(1, "APPROVE"), user_review())
    stopped = apply_fact(state, halt("STOP")).state
    assert (stopped.phase, stopped.lifecycle) == ("USER_REVIEWED", "STOPPING")
    assert stopped.next_action == "CLOSE_TASK" and authorize_closure(stopped) == "COMPLETED"
    assert apply_fact(stopped, halt("STOP")).replayed is True
    with pytest.raises(IllegalTransitionError, match="no further facts"):
        apply_fact(stopped, halt("CANCELLED"))
    with pytest.raises(IllegalTransitionError, match="no further facts"):
        apply_fact(stopped, request(2, 0))


def test_cancellation_after_the_stored_user_review_is_refused() -> None:
    state = build(dev_result(0), request(1), verdict(1, "APPROVE"), user_review())
    with pytest.raises(IllegalTransitionError, match="no further facts"):
        apply_fact(state, halt("CANCELLED"))


@pytest.mark.parametrize(
    ("setup", "refused"),
    [
        ([dev_result(0)], request(1)),
        ([dev_result(0), request(1), verdict(1)], handoff(1)),
    ],
)
def test_stop_blocks_every_dispatch_authorizing_fact(
    setup: list[WorkflowFact], refused: WorkflowFact
) -> None:
    state = build(*setup, halt("STOP"))
    assert state.lifecycle == "STOPPING"
    assert state.next_action == "NONE"
    with pytest.raises(IllegalTransitionError, match="stopping workflow"):
        apply_fact(state, refused)


def test_stop_drains_an_admitted_reviewer_attempt_but_authorizes_no_rework() -> None:
    state = build(dev_result(0), request(1), halt("STOP"))
    drained = apply_fact(state, verdict(1)).state
    assert drained.completed_rounds == 1 and drained.lifecycle == "STOPPING"
    assert drained.next_action == "NONE"
    with pytest.raises(IllegalTransitionError, match="stopping workflow"):
        apply_fact(drained, handoff(1))
    stop_then_cancel = apply_fact(drained, halt("CANCELLED")).state
    assert stop_then_cancel.lifecycle == "CANCELLED"


def test_stop_at_the_boundary_keeps_user_review_available() -> None:
    state = build(dev_result(0), request(1), verdict(1, "APPROVE"), halt("STOP"))
    assert state.next_action == "ENTER_USER_REVIEW"
    assert apply_fact(state, user_review()).state.phase == "USER_REVIEWED"


def test_state_rejects_facts_that_do_not_replay_legally() -> None:
    with pytest.raises(ValidationError):
        WorkflowState(scope=SCOPE, facts=(request(1),))
    with pytest.raises(ValidationError):
        WorkflowState(scope=SCOPE, facts=(dev_result(0), dev_result(0)))
    with pytest.raises(ValidationError):
        WorkflowState(scope=SCOPE, facts=(dev_result(0), request(1), verdict(1), verdict(1)))
    roundtrip = WorkflowState.model_validate(build(*reject_path(3)).model_dump(mode="json"))
    assert roundtrip == build(*reject_path(3))


def test_rework_result_must_come_from_the_handoff_target_step() -> None:
    state = build(dev_result(0), request(1), verdict(1), handoff(1))
    wrong_step = dev_result(1).model_copy(update={"step": step("other")})
    with pytest.raises(IllegalTransitionError, match="handoff target Step"):
        apply_fact(state, wrong_step)
    reviewer_step = dev_result(1).model_copy(update={"step": verdict(1).step})
    with pytest.raises(IllegalTransitionError, match="handoff target Step"):
        apply_fact(state, reviewer_step)
    assert apply_fact(state, dev_result(1)).state.phase == "AWAITING_REVIEW_REQUEST"


def test_step_identities_are_never_shared_between_the_developer_and_the_reviewer() -> None:
    state = build(dev_result(0), request(1))
    reused_step = verdict(1).model_copy(update={"step": step("dev0")})
    with pytest.raises(ContradictoryEvidenceError, match="Step or Attempt"):
        apply_fact(state, reused_step)
    reused_attempt = verdict(1).model_copy(
        update={"step": StepEvidence(**{**step("rev1").model_dump(), "attempt_id": "attempt.dev0"})}
    )
    with pytest.raises(ContradictoryEvidenceError, match="Step or Attempt"):
        apply_fact(state, reused_attempt)
    reviewer_step_as_target = handoff(1).model_copy(update={"target_step_id": "step.rev1"})
    with pytest.raises(ContradictoryEvidenceError, match="target Step"):
        apply_fact(build(dev_result(0), request(1), verdict(1)), reviewer_step_as_target)
    with pytest.raises(ContradictoryEvidenceError, match="Step or Attempt"):
        apply_fact(state, invalid(1).model_copy(update={"step": step("dev0")}))


@pytest.mark.parametrize(
    "update",
    [
        {"reviewer_role_revision": 2},
        {"reviewer_agent_revision": 2},
        {"reviewer_role_id": "role.other"},
        {"reviewer_agent_id": "agent.other"},
        {"task_input_sha256": digest("changed")},
    ],
)
def test_later_requests_keep_the_round_one_role_agent_and_input_pins(
    update: dict[str, object],
) -> None:
    state = build(*reject_path(1))
    with pytest.raises(ContradictoryEvidenceError, match="round 1"):
        apply_fact(state, request(2).model_copy(update=update))
    assert apply_fact(state, request(2)).state.phase == "REVIEW_PENDING"


@pytest.mark.parametrize(
    "case",
    ["request_as_result", "report_as_result", "report_as_request", "handoff_as_report"],
)
def test_one_artifact_id_never_names_two_kinds_or_contents(case: str) -> None:
    if case == "request_as_result":
        state = build(dev_result(0))
        fact: WorkflowFact = request(1).model_copy(update={"request_artifact": aref("result.0")})
    elif case == "report_as_result":
        state = build(dev_result(0), request(1))
        fact = verdict(1).model_copy(update={"report_artifact": aref("result.0")})
    elif case == "report_as_request":
        state = build(dev_result(0), request(1))
        fact = verdict(1).model_copy(update={"report_artifact": aref("request.1")})
    else:
        state = build(dev_result(0), request(1), verdict(1))
        fact = handoff(1).model_copy(update={"handoff_artifact": aref("report.1")})
    with pytest.raises(ContradictoryEvidenceError, match="artifact identity"):
        apply_fact(state, fact)


def test_ordinary_illegal_sequences_are_not_contradictions() -> None:
    state = build(dev_result(0))
    with pytest.raises(IllegalTransitionError) as caught:
        apply_fact(state, verdict(1))
    assert not isinstance(caught.value, ContradictoryEvidenceError)
    assert not issubclass(FactConflictError, IllegalTransitionError)


def expected_next(state: WorkflowState, rng: random.Random) -> WorkflowFact | None:
    done = state.completed_rounds
    phase = state.phase
    if phase == "AWAITING_DEVELOPER_RESULT":
        return dev_result(0)
    if phase == "AWAITING_REVIEW_REQUEST":
        return request(done + 1)
    if phase == "REVIEW_PENDING":
        return verdict(done + 1, rng.choice(["REJECT", "REJECT", "APPROVE"]))
    if phase == "REWORK_HANDOFF_DUE":
        return handoff(done)
    if phase == "REWORK_PENDING":
        return (
            dev_result(done)
            if rng.random() < 0.85
            else same_result(rng.randrange(0, done), "s", done)
        )
    return None


def noise_facts(rng: random.Random) -> list[WorkflowFact]:
    """Well-formed but stale, wrong-round, replayed or role-violating facts."""
    pool: list[WorkflowFact] = [
        user_review("APPROVED", rng.randrange(0, 4)),
        user_review("REJECTED", rng.randrange(0, 4)),
        dev_result(rng.randrange(0, 5)),
        dev_result(rng.randrange(0, 5), author="REVIEWER_TESTER"),
    ]
    if rng.random() < 0.15:
        pool += [halt("STOP"), halt("CANCELLED")]
    for round_number in range(1, MAX_REVIEW_ROUNDS + 1):
        index = rng.randrange(0, 4)
        pool += [
            request(round_number, index),
            request(round_number),
            verdict(round_number, "REJECT", index),
            verdict(round_number, "APPROVE"),
            handoff(round_number),
            invalid(round_number),
        ]
    return pool


def candidate_fact(state: WorkflowState, rng: random.Random) -> WorkflowFact:
    wanted = expected_next(state, rng)
    if wanted is not None and rng.random() < 0.75:
        return wanted
    return rng.choice(noise_facts(rng))


def assert_bounds(state: WorkflowState) -> None:
    requests = [fact for fact in state.facts if isinstance(fact, ReviewRequestFact)]
    verdicts = [fact for fact in state.facts if isinstance(fact, ReviewVerdictFact)]
    handoffs = [fact for fact in state.facts if isinstance(fact, ReworkHandoffFact)]
    assert len(verdicts) <= MAX_REVIEW_ROUNDS and len(requests) <= MAX_REVIEW_ROUNDS
    assert len(handoffs) <= MAX_REWORK_RETURNS
    assert len(requests) - len(verdicts) in (0, 1)
    assert [fact.round_number for fact in verdicts] == list(range(1, len(verdicts) + 1))
    assert state.completed_rounds == len(verdicts)
    assert state.rework_returns == len(handoffs) <= state.completed_rounds
    # Every rework return follows a REJECT and precedes the next round.
    assert all(fact.verdict == "REJECT" for fact in verdicts[: len(handoffs)])
    if state.boundary_reason == "ROUNDS_EXHAUSTED":
        assert len(verdicts) == MAX_REVIEW_ROUNDS and len(handoffs) == MAX_REWORK_RETURNS
    if state.user_review is not None:
        assert state.phase == "USER_REVIEWED"


def test_no_input_sequence_exceeds_the_round_bounds() -> None:
    rng = random.Random(20261110)
    reached_exhaustion = reached_unchanged = reached_review = 0
    for _walk in range(150):
        state = WorkflowState.initial(SCOPE)
        for _ in range(40):
            fact = candidate_fact(state, rng)
            try:
                outcome = apply_fact(state, fact)
            except WorkflowError:
                continue
            assert outcome.state.facts[: len(state.facts)] == state.facts
            state = outcome.state
            assert_bounds(state)
        reached_exhaustion += state.boundary_reason == "ROUNDS_EXHAUSTED"
        reached_unchanged += state.boundary_reason == "UNCHANGED_RESULT"
        reached_review += state.user_review is not None
    # the walk must actually reach the interesting states, or the bounds check proves nothing
    assert reached_exhaustion > 0 and reached_review > 0 and reached_unchanged > 0


def test_exhaustive_short_sequences_respect_the_bounds() -> None:
    """Breadth-first over a fixed fact alphabet; every reachable state keeps the bounds."""
    alphabet: list[WorkflowFact] = [
        dev_result(0), dev_result(1), dev_result(2),
        request(1), request(2), request(3),
        verdict(1), verdict(2), verdict(3), verdict(1, "APPROVE"),
        handoff(1), handoff(2), handoff(3), invalid(1), halt("STOP"),
    ]  # fmt: skip
    frontier = [WorkflowState.initial(SCOPE)]
    seen = {frontier[0].facts}
    longest = 0
    for _depth in range(9):
        next_frontier: list[WorkflowState] = []
        for state in frontier:
            for fact in alphabet:
                try:
                    candidate = apply_fact(state, fact).state
                except WorkflowError:
                    continue
                if candidate.facts in seen:
                    continue
                seen.add(candidate.facts)
                assert_bounds(candidate)
                longest = max(longest, len(candidate.facts))
                next_frontier.append(candidate)
        frontier = next_frontier
    assert longest >= 8
