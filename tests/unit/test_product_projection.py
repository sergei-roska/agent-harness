"""PRODUCT projection: per-Attempt outcomes, decisions, UNKNOWN, reconciliation and Run end."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from product_support import (
    BASE,
    COMMIT_A,
    CONTINUE,
    END,
    RESULT_BYTES,
    ProductEnv,
    add_action,
    add_attempt,
    at,
    dispatch,
    head_bundle,
    head_task,
    journal_allow,
    live_intent,
    make_action_record,
    make_env,
    make_plan,
    make_result,
    publish_raw,
    receive,
    record_attempt_receipt,
    restamp,
    rewrite_run,
    run_attempt,
    set_task_state,
    switch_to,
)
from pydantic import ValidationError

from agent_harness.contracts.execution import AttemptReconciliation, ConfiningRule
from agent_harness.core.product_projection import (
    ProductProjection,
    ProductProjectionConflict,
    ProductProjectionInconsistentEvidence,
    ProductProjectionIneligible,
    RunDecision,
    StepDecision,
    end_product_run,
    project_product_attempt,
    reconcile_product_attempt,
)
from agent_harness.state import ExecutionStoreConflict

SETTLED = {"SUCCEEDED": "COMPLETED", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}


def project(
    env: ProductEnv, attempt_id: str = "attempt.one", decision: Any = CONTINUE, **kw: Any
) -> ProductProjection:
    return project_product_attempt(env.scope, attempt_id, decision, **env.ports(**kw))


def reconcile(
    env: ProductEnv,
    attempt_id: str = "attempt.one",
    *,
    actor: str = "USER",
    rules: tuple[ConfiningRule, ...] = (),
    decision: Any = CONTINUE,
    decided: int = 90,
    **kw: Any,
) -> ProductProjection:
    record = AttemptReconciliation(
        actor_kind=actor,  # type: ignore[arg-type]
        actor_id="user.operator" if actor == "USER" else "runner.product",
        decided_at=at(decided),
        reason="Workspace inspected after the crash.",
        workspace_commit_id=COMMIT_A,
        confining_rules=rules,
    )
    return reconcile_product_attempt(env.scope, attempt_id, record, decision, **env.ports(**kw))


def end_run(env: ProductEnv, state: str = "COMPLETED", **kw: Any) -> ProductProjection:
    return end_product_run(
        env.scope,
        RunDecision(state=state, decided_at=at(95), **kw),  # type: ignore[arg-type]
        execution_store=env.execution_store,
        task_store=env.task_store,
    )


def revision(env: ProductEnv) -> int:
    return head_bundle(env).storage_revision


def respond(env: ProductEnv, plan: Any, result: Any, *actions: Any) -> None:
    from agent_harness.contracts import ProviderEventBatch
    from agent_harness.providers import ProviderAdapterResult

    env.invocation_store.record_response(
        plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=plan.request, result=result), actions=actions
        ),
    )


def live_attempt(
    env: ProductEnv, *, journal: bool = True, record_action: bool = True
) -> tuple[Any, Any]:
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    plan = make_plan(env, "attempt.one")
    intent = live_intent(plan, "cmd")
    if record_action:
        add_action(env, intent)
    dispatch(env, plan)
    if journal:
        journal_allow(env, plan, intent)
    return plan, intent


# ---------------------------------------------------------------------------
# Settled receipts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["SUCCEEDED", "FAILED", "CANCELLED"])
def test_settled_receipt_sets_the_attempt_only_and_keeps_step_and_run_open(
    tmp_path: Path, outcome: str
) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", outcome)
    before = head_bundle(env)

    result = project(env)

    assert result.status == "PROJECTED"
    assert result.attempt_outcome == outcome
    assert result.step_state == "RUNNING"
    assert result.run_state == "RUNNING"
    after = head_bundle(env).bundle
    attempt = after.attempts[0]
    assert attempt.outcome == outcome
    assert attempt.started_at == at(-60) and attempt.finished_at == at(-50)
    assert attempt.updated_at == at(-50)
    assert after.steps[0].state == "RUNNING" and after.steps[0].finished_at is None
    assert after.run.state == "RUNNING" and after.run.finished_at is None
    assert after.run.updated_at == at(-50) and after.task.updated_at == at(-50)
    assert head_bundle(env).storage_revision == before.storage_revision + 1
    # Every other field is unchanged.
    assert after.snapshot == before.bundle.snapshot and after.actions == ()


def test_pending_attempt_with_a_cancelled_receipt_that_never_started_projects(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "CANCELLED", running=False)
    result = project(env)
    assert result.attempt_outcome == "CANCELLED"
    attempt = head_bundle(env).bundle.attempts[0]
    assert attempt.started_at is None and attempt.finished_at == at(-50)


def test_reinvocation_is_a_fixed_point_without_a_write(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    first = project(env)
    revision_after = revision(env)

    again = project(env)

    assert again.status == "ALREADY_PROJECTED"
    assert again.run_storage_revision == first.run_storage_revision == revision_after
    assert revision(env) == revision_after
    # Still a no-op once the Task head has moved on.
    set_task_state(env, "WAITING_FOR_QUOTA")
    assert project(env).status == "ALREADY_PROJECTED"


def test_retry_after_a_failed_attempt_keeps_one_step_with_two_attempts(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env)
    run_attempt(env, "attempt.two", "SUCCEEDED", number=2, created=-45, base=-40)

    result = project(env, "attempt.two", END)

    assert result.attempt_outcome == "SUCCEEDED" and result.step_state == "COMPLETED"
    bundle = head_bundle(env).bundle
    assert [item.outcome for item in bundle.attempts] == ["FAILED", "SUCCEEDED"]
    step = bundle.steps[0]
    assert step.state == "COMPLETED" and step.finished_at == at(-30)
    assert bundle.run.state == "RUNNING"  # the Run ends only by its own decision


def test_end_decision_maps_the_outcome_to_the_step_state(tmp_path: Path) -> None:
    for outcome, state in SETTLED.items():
        env = make_env(tmp_path / outcome)
        run_attempt(env, "attempt.one", outcome)
        result = project(env, decision=END)
        assert result.step_state == state
        assert head_bundle(env).bundle.run.state == "RUNNING"


def test_end_decision_after_a_continue_projection_is_applied_on_top(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env)
    result = project(env, decision=StepDecision(kind="END", end_reason="LIMIT_REACHED"))
    assert result.status == "PROJECTED" and result.step_state == "FAILED"
    assert head_bundle(env).bundle.steps[0].end_reason == "LIMIT_REACHED"
    # The same decision again is a fixed point; a different one is refused.
    assert project(env, decision=StepDecision(kind="END", end_reason="LIMIT_REACHED")).status == (
        "ALREADY_PROJECTED"
    )
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env, decision=END)
    with pytest.raises(ProductProjectionIneligible):
        project(env, decision=CONTINUE)


def test_switch_ends_the_step_with_quota_and_opens_a_step_for_another_agent(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")

    result = project(env, decision=switch_to("beta"))

    assert result.status == "PROJECTED" and result.step_state == "FAILED"
    bundle = head_bundle(env).bundle
    first, second = bundle.steps
    assert (first.state, first.end_reason, first.finished_at) == ("FAILED", "QUOTA", at(-50))
    assert (second.step_id, second.agent_id, second.state) == ("step.two", "agent.beta", "PENDING")
    assert second.created_at == at(100)
    assert bundle.run.state == "RUNNING" and bundle.run.updated_at == at(100)
    assert project(env, decision=switch_to("beta")).status == "ALREADY_PROJECTED"
    assert len(head_bundle(env).bundle.steps) == 2


@pytest.mark.parametrize(
    "decision,attempt_outcome",
    [
        (switch_to("alpha"), "FAILED"),  # the same Agent
        (switch_to("gamma"), "FAILED"),  # another Role
        (switch_to("beta"), "SUCCEEDED"),  # only a FAILED Attempt switches
        (switch_to("beta"), "CANCELLED"),
        (switch_to("missing"), "FAILED"),
    ],
)
def test_invalid_switches_are_refused_and_write_nothing(
    tmp_path: Path, decision: StepDecision, attempt_outcome: str
) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", attempt_outcome)
    before = revision(env)
    with pytest.raises(ProductProjectionIneligible):
        project(env, decision=decision)
    assert revision(env) == before


def test_switch_cannot_open_the_next_step_before_the_attempt_ended(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")  # finishes at -50
    before = revision(env)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env, decision=switch_to("beta", seconds=-51))
    assert revision(env) == before


def test_end_or_switch_needs_the_final_attempt_of_the_last_step(tmp_path: Path) -> None:
    env = make_env(
        tmp_path,
        initial_attempts=(
            ("attempt.one", 1, -80, -60),
            ("attempt.two", 2, -45, -40),
        ),
    )
    record_attempt_receipt(env, "attempt.one", "FAILED", base=-60)
    record_attempt_receipt(env, "attempt.two", "FAILED", number=2, base=-40)
    with pytest.raises(ProductProjectionIneligible):
        project(env, "attempt.one", END)  # not the final Attempt of the Step
    project(env, "attempt.one")
    project(env, "attempt.two", switch_to("beta", "step.two"))
    # The first Step is no longer the last one.
    with pytest.raises(ProductProjectionIneligible):
        project(env, "attempt.one", END)  # no longer the final Attempt either


def test_end_needs_every_other_attempt_of_the_step_terminal(tmp_path: Path) -> None:
    env = make_env(
        tmp_path,
        initial_attempts=(
            ("attempt.one", 1, -80, -60),
            ("attempt.two", 2, -45, -40),
        ),
    )
    record_attempt_receipt(env, "attempt.one", "FAILED", base=-60)  # still RUNNING
    record_attempt_receipt(env, "attempt.two", "SUCCEEDED", number=2, base=-40)
    with pytest.raises(ProductProjectionIneligible):
        project(env, "attempt.two", END)


def test_end_reason_needs_a_failed_attempt(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "SUCCEEDED")
    with pytest.raises(ProductProjectionIneligible):
        project(env, decision=StepDecision(kind="END", end_reason="QUOTA"))


def test_decision_model_rejects_inconsistent_shapes() -> None:
    with pytest.raises(ValidationError):
        StepDecision(kind="SWITCH")
    with pytest.raises(ValidationError):
        StepDecision(kind="CONTINUE", end_reason="QUOTA")
    with pytest.raises(ValidationError):
        StepDecision(kind="END", next_step_id="step.x")
    with pytest.raises(ValidationError):
        RunDecision(state="COMPLETED", decided_at=BASE, end_reason="LIMIT_REACHED")


def test_projection_does_not_use_the_run_checkpoint_reference(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    assert head_bundle(env).bundle.run.checkpoint_ref is None
    assert project(env).status == "PROJECTED"


# ---------------------------------------------------------------------------
# Ineligible and inconsistent states
# ---------------------------------------------------------------------------


def test_missing_attempt_planned_invocation_and_missing_invocation_are_ineligible(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    with pytest.raises(ProductProjectionIneligible):
        project(env, "attempt.missing")
    add_attempt(env, "attempt.one")
    with pytest.raises(ProductProjectionIneligible):
        project(env)  # no retained invocation
    plan = make_plan(env, "attempt.one")
    env.invocation_store.register_invocation(plan)
    with pytest.raises(ProductProjectionIneligible):
        project(env)  # PLANNED: never dispatched


def test_a_fixture_run_and_a_foreign_task_state_are_ineligible(tmp_path: Path) -> None:
    fixture = make_env(tmp_path / "fixture", task_runner_kind="FIXTURE")
    run_attempt(fixture, "attempt.one")
    with pytest.raises(ProductProjectionIneligible):
        project(fixture)

    env = make_env(tmp_path / "product")
    run_attempt(env, "attempt.one")
    set_task_state(env, "WAITING_FOR_QUOTA")
    set_task_state(env, "RUNNING")
    assert project(env).status == "PROJECTED"  # every open Task state permits the write


def test_a_terminal_task_or_run_blocks_the_write(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")

    def mutate(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["run"].update(state="FAILED", finished_at=at(-40))

    rewrite_run(env, mutate)
    with pytest.raises(ProductProjectionIneligible):
        project(env)


def test_task_not_selecting_the_run_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=False)
    run_attempt(env, "attempt.one")
    with pytest.raises(ProductProjectionIneligible):
        project(env)  # PENDING, no selected Run


def test_effects_and_action_evidence_contradictions_are_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    plan, intent = live_attempt(env)
    respond(env, plan, make_result(plan, "SUCCEEDED", effects="NONE"), make_action_record(intent))
    before = revision(env)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env)  # effects NONE contradicts a SUCCEEDED action
    assert revision(env) == before


def test_attempt_timing_must_match_the_receipt(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-61)
    plan = make_plan(env, "attempt.one")
    receive(env, plan, make_result(plan, "SUCCEEDED"))  # started_at -60
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env)


# ---------------------------------------------------------------------------
# Live actions through the journal
# ---------------------------------------------------------------------------


def test_journaled_live_action_is_merged_into_the_bundle(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    plan, intent = live_attempt(env)
    from agent_harness.contracts import ProviderEventBatch
    from agent_harness.providers import ProviderAdapterResult

    env.invocation_store.record_response(
        plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(
                request=plan.request, result=make_result(plan, "SUCCEEDED", effects="COMPLETE")
            ),
            actions=(make_action_record(intent, "SUCCEEDED"),),
        ),
    )

    result = project(env)

    assert result.status == "PROJECTED"
    action = head_bundle(env).bundle.actions[0]
    assert action.outcome == "SUCCEEDED"
    assert (action.dispatched_at, action.finished_at) == (at(-58), at(-56))


def test_live_plan_without_the_journal_port_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    with pytest.raises(ProductProjectionIneligible):
        project(env, live_actions=None)


def test_response_action_missing_from_the_bundle_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    plan, intent = live_attempt(env, record_action=False)
    from agent_harness.contracts import ProviderEventBatch
    from agent_harness.providers import ProviderAdapterResult

    env.invocation_store.record_response(
        plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(
                request=plan.request, result=make_result(plan, "SUCCEEDED", effects="COMPLETE")
            ),
            actions=(make_action_record(intent, "SUCCEEDED"),),
        ),
    )
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env)


# ---------------------------------------------------------------------------
# UNKNOWN Attempts and Task RECOVERING
# ---------------------------------------------------------------------------


def test_dispatched_invocation_without_a_receipt_is_unknown_and_recovering(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    before = head_bundle(env).bundle

    result = project(env)

    assert result.status == "UNKNOWN" and result.attempt_outcome == "UNKNOWN"
    assert result.task_state == "RECOVERING" and result.receipt_fingerprint is None
    assert head_task(env).task.state == "RECOVERING"
    after = head_bundle(env).bundle
    assert after.attempts[0].outcome == "UNKNOWN"
    assert after.steps == before.steps and after.run == before.run
    # Exact re-invocation: no write anywhere.
    bundle_revision, task_revision = revision(env), head_task(env).storage_revision
    assert project(env).status == "UNKNOWN"
    assert (revision(env), head_task(env).storage_revision) == (bundle_revision, task_revision)


@pytest.mark.parametrize(
    "changes",
    [
        {"process_terminated": False},
        {"process_terminated": None},
        {"outcome": "UNKNOWN", "effects": "UNKNOWN", "finished_at": None},
        {"outcome": "FAILED", "effects": "UNKNOWN"},
        {"outcome": "FAILED", "effects": "PARTIAL"},
    ],
)
def test_unsettled_receipts_are_unknown(tmp_path: Path, changes: dict[str, Any]) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    plan = make_plan(env, "attempt.one")
    receive(env, plan, make_result(plan, **changes))
    result = project(env)
    assert result.attempt_outcome == "UNKNOWN" and result.task_state == "RECOVERING"


def test_unsettled_action_in_the_receipt_is_unknown(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    plan, intent = live_attempt(env)
    from agent_harness.contracts import ProviderEventBatch
    from agent_harness.providers import ProviderAdapterResult

    env.invocation_store.record_response(
        plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=plan.request, result=make_result(plan, "FAILED")),
            actions=(make_action_record(intent, "DISPATCHED"),),
        ),
    )
    assert project(env).attempt_outcome == "UNKNOWN"


def test_unknown_allows_no_step_decision(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    for decision in (END, switch_to("beta")):
        with pytest.raises(ProductProjectionIneligible):
            project(env, decision=decision)
    assert head_bundle(env).bundle.attempts[0].outcome == "RUNNING"


def test_crash_between_the_bundle_write_and_the_task_write_is_completed_by_reinvocation(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))

    class Crashing:
        def __init__(self, inner: Any) -> None:
            self.inner = inner

        def get_task(self, key: Any) -> Any:
            return self.inner.get_task(key)

        def write_task(self, request: Any) -> Any:
            raise ExecutionStoreConflict("simulated crash before the Task write")

    with pytest.raises(ExecutionStoreConflict):
        project(env, task_store=Crashing(env.task_store))
    assert head_bundle(env).bundle.attempts[0].outcome == "UNKNOWN"
    assert head_task(env).task.state == "RUNNING"

    result = project(env)

    assert result.status == "UNKNOWN" and result.task_state == "RECOVERING"
    assert head_task(env).task.state == "RECOVERING"


def test_a_terminal_attempt_with_an_unsettled_receipt_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    plan = make_plan(env, "attempt.one")
    receive(env, plan, make_result(plan, process_terminated=False))

    def mutate(data: dict[str, Any]) -> None:
        restamp(data, at(-50))
        data["attempts"][0].update(outcome="FAILED", finished_at=at(-50), updated_at=at(-50))

    rewrite_run(env, mutate)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env)


def test_an_unknown_attempt_with_a_settled_receipt_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    rewrite_run(env, lambda d: d["attempts"][0].update(outcome="UNKNOWN"))
    with pytest.raises(ProductProjectionInconsistentEvidence):
        project(env)


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def unknown_attempt(env: ProductEnv, *, allow: bool = False) -> tuple[Any, Any]:
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    plan = make_plan(env, "attempt.one")
    intent = live_intent(plan, "cmd")
    add_action(env, intent)
    dispatch(env, plan)
    if allow:
        journal_allow(env, plan, intent)
    project(env)
    return plan, intent


def test_user_reconciliation_fails_the_attempt_with_unknown_effects(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env, allow=True)

    result = reconcile(env)

    assert result.status == "RECONCILED" and result.attempt_outcome == "FAILED"
    bundle = head_bundle(env).bundle
    attempt = bundle.attempts[0]
    assert attempt.outcome == "FAILED" and attempt.finished_at == at(90)
    assert attempt.reconciliation is not None
    assert (attempt.reconciliation.actor_kind, attempt.reconciliation.effects) == (
        "USER",
        "UNKNOWN",
    )
    assert attempt.reconciliation.workspace_commit_id == COMMIT_A
    assert bundle.actions[0].outcome == "UNKNOWN"
    assert head_task(env).task.state == "RECOVERING"  # resuming is the runner's separate step
    assert reconcile(env).status == "ALREADY_RECONCILED"


def test_runner_record_without_an_unknown_allow_is_accepted(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env, allow=False)  # an INTENT-only journal: nothing was ever allowed
    assert reconcile(env, actor="RUNNER").status == "RECONCILED"


def test_runner_record_needs_a_confining_rule_for_every_unknown_allow(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env, allow=True)
    before = revision(env)
    with pytest.raises(ProductProjectionIneligible):
        reconcile(env, actor="RUNNER")
    assert revision(env) == before

    rules = (ConfiningRule(action_id="action.cmd", rule_id="rule.workspace-only"),)
    result = reconcile(env, actor="RUNNER", rules=rules)
    assert result.status == "RECONCILED"
    stored = head_bundle(env).bundle.attempts[0].reconciliation
    assert stored is not None and stored.confining_rules == rules


def test_a_confining_rule_for_a_settled_or_unknown_action_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env, allow=False)
    rules = (ConfiningRule(action_id="action.cmd", rule_id="rule.workspace-only"),)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        reconcile(env, actor="RUNNER", rules=rules)  # the action was never allowed


def test_user_record_may_not_name_rules() -> None:
    with pytest.raises(ValidationError):
        AttemptReconciliation(
            actor_kind="USER",
            actor_id="user.operator",
            decided_at=BASE,
            reason="x",
            workspace_commit_id=COMMIT_A,
            confining_rules=(ConfiningRule(action_id="action.a", rule_id="rule.a"),),
        )


def test_only_an_unknown_attempt_with_an_unsettled_receipt_is_reconciled(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    with pytest.raises(ProductProjectionIneligible):
        reconcile(env)  # still RUNNING: project it first

    env2 = make_env(tmp_path / "settled")
    run_attempt(env2, "attempt.one")
    rewrite_run(env2, lambda d: d["attempts"][0].update(outcome="UNKNOWN"))
    with pytest.raises(ProductProjectionInconsistentEvidence):
        reconcile(env2)  # a settled receipt is projected, not reconciled


def test_reconciliation_chronology_and_a_different_second_record_are_refused(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        reconcile(env, decided=-70)  # before the Attempt started
    reconcile(env)
    with pytest.raises(ProductProjectionInconsistentEvidence):
        reconcile(env, decided=91)


def test_reconciled_attempt_cannot_be_projected_again(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env)
    reconcile(env)
    with pytest.raises(ProductProjectionIneligible):
        project(env)


def test_reconciliation_with_a_step_decision_ends_the_step(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    unknown_attempt(env)
    result = reconcile(env, decision=END)
    assert result.step_state == "FAILED"
    assert head_bundle(env).bundle.steps[0].state == "FAILED"


def test_attempt_with_a_planned_only_invocation_cannot_be_reconciled(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    env.invocation_store.register_invocation(make_plan(env, "attempt.one"))
    rewrite_run(env, lambda d: d["attempts"][0].update(outcome="UNKNOWN"))
    with pytest.raises(ProductProjectionIneligible):
        reconcile(env)


# ---------------------------------------------------------------------------
# Run end
# ---------------------------------------------------------------------------


def ended_step(env: ProductEnv, outcome: str = "SUCCEEDED") -> None:
    run_attempt(env, "attempt.one", outcome)
    project(env, decision=END)


def test_run_ends_in_the_state_of_its_last_step_once(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    ended_step(env)

    result = end_run(env, "COMPLETED")

    assert result.status == "RUN_ENDED" and result.run_state == "COMPLETED"
    bundle = head_bundle(env).bundle
    assert bundle.run.state == "COMPLETED" and bundle.run.finished_at == at(95)
    assert bundle.run.updated_at == at(95) and bundle.task.updated_at == at(95)
    assert end_run(env, "COMPLETED").status == "ALREADY_ENDED"
    with pytest.raises(ProductProjectionIneligible):
        end_run(env, "FAILED")  # not the last Step's state


def test_run_end_requires_every_step_and_attempt_terminal(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env)  # Step still RUNNING
    with pytest.raises(ProductProjectionIneligible):
        end_run(env, "COMPLETED")

    env2 = make_env(tmp_path / "unknown")
    add_attempt(env2, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env2, make_plan(env2, "attempt.one"))
    project(env2)

    def fail_step(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["steps"][0].update(state="FAILED", finished_at=at(-40))

    rewrite_run(env2, fail_step)
    with pytest.raises(ProductProjectionIneligible):
        end_run(env2, "FAILED")  # an UNKNOWN Attempt must be reconciled first


def test_run_state_must_equal_the_last_step_state(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    ended_step(env, "SUCCEEDED")
    for state in ("FAILED", "CANCELLED"):
        with pytest.raises(ProductProjectionIneligible):
            end_run(env, state)


def test_failed_run_records_the_limit_reason(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, decision=StepDecision(kind="END", end_reason="LIMIT_REACHED"))
    end_run(env, "FAILED", end_reason="LIMIT_REACHED")
    bundle = head_bundle(env).bundle
    assert (bundle.run.state, bundle.run.end_reason) == ("FAILED", "LIMIT_REACHED")


def test_run_end_requires_declared_artifacts(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    ended_step(env)
    # An undeclared Run artifact (a publisher that stopped between its Run and Task commits).
    from product_support import make_record

    record = make_record(env, "artifact.orphan", RESULT_BYTES, -55)
    env.content_store.save_artifact(record, RESULT_BYTES)
    rewrite_run(
        env,
        lambda d: d.update(artifacts=[*d["artifacts"], record.model_dump(mode="python")]),
    )
    with pytest.raises(ProductProjectionIneligible):
        end_run(env, "COMPLETED")


def test_run_end_without_steps_is_failed_or_cancelled_only(tmp_path: Path) -> None:
    env = make_env(tmp_path, initial_step=False)
    with pytest.raises(ProductProjectionIneligible):
        end_run(env, "COMPLETED")
    assert end_run(env, "CANCELLED").status == "RUN_ENDED"


def test_run_end_ignores_other_artifacts_when_declared(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    ended_step(env)
    publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    assert end_run(env, "COMPLETED").status == "RUN_ENDED"


# ---------------------------------------------------------------------------
# Races
# ---------------------------------------------------------------------------


class RacyExecutionStore:
    """Delegating store that runs a hook right after a numbered get_run_bundle returns."""

    def __init__(self, inner: Any, hooks: dict[int, Any], *, race_write: Any = None) -> None:
        self.inner = inner
        self.hooks = hooks
        self.race_write = race_write
        self.gets = 0

    def get_run_bundle(self, scope: Any) -> Any:
        self.gets += 1
        result = self.inner.get_run_bundle(scope)
        hook = self.hooks.get(self.gets)
        if hook is not None:
            hook()
        return result

    def get_artifact(self, reference: Any) -> Any:
        return self.inner.get_artifact(reference)

    def write_run_bundle(self, request: Any) -> Any:
        if self.race_write is not None:
            hook, self.race_write = self.race_write, None
            hook()
        return self.inner.write_run_bundle(request)


def touch_run(env: ProductEnv) -> None:
    def mutate(data: dict[str, Any]) -> None:
        later = data["task"]["updated_at"] + (at(1) - at(0))
        data["run"]["updated_at"] = later
        data["task"]["updated_at"] = later

    rewrite_run(env, mutate)


def test_a_competing_write_before_the_second_check_is_absorbed(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    racy = RacyExecutionStore(env.execution_store, {1: lambda: touch_run(env)})

    result = project(env, execution_store=racy)

    assert result.status == "PROJECTED"
    bundle = head_bundle(env).bundle
    assert bundle.attempts[0].outcome == "SUCCEEDED"


def test_a_lost_compare_and_swap_is_a_conflict_with_the_cause_chained(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    racy = RacyExecutionStore(env.execution_store, {}, race_write=lambda: touch_run(env))

    with pytest.raises(ProductProjectionConflict) as caught:
        project(env, execution_store=racy)

    assert isinstance(caught.value.__cause__, ExecutionStoreConflict)
    assert head_bundle(env).bundle.attempts[0].outcome == "RUNNING"
    assert project(env).status == "PROJECTED"  # re-invocation re-checks the new head
