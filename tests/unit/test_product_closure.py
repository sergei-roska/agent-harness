"""PRODUCT closure: coordinator rules, journal bindings, stored review decision, replay."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from closure_fixtures import build_chain
from product_support import (
    COMMIT_A,
    COMMIT_B,
    CONTINUE,
    END,
    RESULT_BYTES,
    ProductEnv,
    at,
    build_completed_ready,
    head_bundle,
    head_task,
    make_env,
    make_report,
    make_review,
    publish_raw,
    publish_report,
    record_review_decision,
    restamp,
    rewrite_run,
    run_attempt,
    switch_to,
    write_task,
)

from agent_harness.contracts.evaluation import EvaluationValidationError
from agent_harness.contracts.execution import AttemptReconciliation
from agent_harness.core import ArtifactPublicationIneligible, publish_result_artifact
from agent_harness.core.product_closure import close_product_task, close_task_for_runner_kind
from agent_harness.core.product_projection import (
    RunDecision,
    StepDecision,
    end_product_run,
    project_product_attempt,
    reconcile_product_attempt,
)
from agent_harness.core.task_closure import (
    TaskClosure,
    TaskClosureConflict,
    TaskClosureError,
    TaskClosureInconsistentEvidence,
    TaskClosureIneligible,
    close_task,
)
from agent_harness.state import (
    StorageCorruptionError,
    TaskReferenceError,
    TaskStoreConflict,
)
from agent_harness.state.tasks import ProductAttemptEvidence, ProductClosureEvidence

pytestmark = pytest.mark.filterwarnings("ignore")


def close(env: ProductEnv, **overrides: Any) -> TaskClosure:
    return close_product_task(env.key, **env.closer(**overrides))


def project(env: ProductEnv, attempt_id: str, decision: Any = CONTINUE) -> Any:
    return project_product_attempt(env.scope, attempt_id, decision, **env.ports())


def end_run(env: ProductEnv, state: str, seconds: int = 95, **kw: Any) -> Any:
    return end_product_run(
        env.scope,
        RunDecision(state=state, decided_at=at(seconds), **kw),  # type: ignore[arg-type]
        execution_store=env.execution_store,
        task_store=env.task_store,
    )


def task_revision(env: ProductEnv) -> int:
    return head_task(env).storage_revision


def reconciled_attempt(env: ProductEnv, decision: Any = END) -> None:
    from product_support import add_attempt, dispatch, make_plan

    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    project(env, "attempt.one")
    record = AttemptReconciliation(
        actor_kind="USER",
        actor_id="user.operator",
        decided_at=at(90),
        reason="Workspace inspected after the crash.",
        workspace_commit_id=COMMIT_A,
    )
    reconcile_product_attempt(env.scope, "attempt.one", record, decision, **env.ports())
    write_task(env, state="RUNNING", updated_at=at(91), reason="Resume after reconciliation.")


# ---------------------------------------------------------------------------
# Closing paths
# ---------------------------------------------------------------------------


def test_approved_review_completes_the_task(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    review = build_completed_ready(env)

    closure = close(env)

    assert closure.status == "CLOSED" and closure.task_state == "COMPLETED"
    head = head_task(env)
    assert head.task.state == "COMPLETED" and head.task.finished_at == head.task.updated_at
    assert head.review == review and head.review.dispatch_forbidden is True
    evidence = head.closure
    assert evidence is not None and evidence.run_state == "COMPLETED"
    assert evidence.attempt_id is None and evidence.invocation_fingerprint is None
    assert evidence.evaluation is not None and evidence.evaluation.outcome == "PASSED"
    assert evidence.evaluation.plan_sha256 == env.plan_pin
    assert evidence.product is not None
    (attempt,) = evidence.product.attempts
    assert (attempt.attempt_id, attempt.basis) == ("attempt.one", "RECEIPT")
    assert attempt.invocation_fingerprint is not None
    assert closure.evidence == evidence


def test_replay_is_a_fixed_point_and_survives_a_reopened_store(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env)
    first = close(env)
    revision = task_revision(env)

    again = close(env)

    assert again.status == "ALREADY_CLOSED" and again.evidence == first.evidence
    assert task_revision(env) == revision
    reopened = env.reopen_tasks()
    assert reopened.get_task(env.key) == head_task(env)
    assert close(env, task_store=reopened).status == "ALREADY_CLOSED"


def test_rejected_review_fails_the_task_without_the_head_commit(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env, decision="REJECTED", head_commit=COMMIT_A)

    closure = close(env)

    assert closure.task_state == "FAILED"
    evidence = head_task(env).closure
    assert evidence is not None and evidence.run_state == "COMPLETED"
    assert evidence.evaluation is not None and evidence.evaluation.outcome == "FAILED"


def test_failed_run_closes_failed_without_a_review(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one", StepDecision(kind="END", end_reason="LIMIT_REACHED"))
    end_run(env, "FAILED", end_reason="LIMIT_REACHED")

    assert close(env).task_state == "FAILED"
    head = head_task(env)
    assert head.review is None
    assert head.closure is not None and head.closure.evaluation is None
    assert head.closure.run_state == "FAILED"


def test_cancelled_run_closes_cancelled(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "CANCELLED")
    project(env, "attempt.one", END)
    end_run(env, "CANCELLED")
    assert close(env).task_state == "CANCELLED"


def test_cancel_while_a_review_waits_closes_cancelled(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "SUCCEEDED")
    project(env, "attempt.one")  # CONTINUE: the Step waits for the review
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await review.")
    write_task(env, state="RUNNING", updated_at=at(41), reason="Cancel requested.")
    project(env, "attempt.one", StepDecision(kind="CANCEL"))
    end_run(env, "CANCELLED")
    assert close(env).task_state == "CANCELLED"


@pytest.mark.parametrize("run_state", ["FAILED", "CANCELLED"])
def test_reconciled_final_attempt_closes_failed_or_cancelled(
    tmp_path: Path, run_state: str
) -> None:
    env = make_env(tmp_path)
    reconciled_attempt(env, END if run_state == "FAILED" else StepDecision(kind="CANCEL"))
    end_run(env, run_state, seconds=95)

    closure = close(env)

    assert closure.task_state == run_state
    evidence = head_task(env).closure
    assert evidence is not None and evidence.product is not None
    (attempt,) = evidence.product.attempts
    assert attempt.basis == "RECONCILED" and attempt.invocation_fingerprint is None


def test_reconciled_task_closes_from_recovering_without_resuming(tmp_path: Path) -> None:
    from product_support import add_attempt, dispatch, make_plan

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    project(env, "attempt.one")
    record = AttemptReconciliation(
        actor_kind="USER",
        actor_id="user.operator",
        decided_at=at(90),
        reason="Workspace inspected after the crash.",
        workspace_commit_id=COMMIT_A,
    )
    reconcile_product_attempt(env.scope, "attempt.one", record, END, **env.ports())
    end_run(env, "FAILED")
    assert head_task(env).task.state == "RECOVERING"

    assert close(env).task_state == "FAILED"


def test_switch_then_success_completes_with_both_steps_and_attempts(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one", switch_to("beta", seconds=-45))
    run_attempt(
        env, "attempt.two", "SUCCEEDED", step_id="step.two", agent="beta", created=-44, base=-40
    )
    project(env, "attempt.two", END)
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref)
    record_review_decision(env, review)
    publish_report(env, make_report(env, review))
    end_run(env, "COMPLETED", seconds=70)

    assert close(env).task_state == "COMPLETED"
    evidence = head_task(env).closure
    assert evidence is not None and evidence.product is not None
    assert [item.attempt_id for item in evidence.product.attempts] == ["attempt.one", "attempt.two"]
    assert [item.basis for item in evidence.product.attempts] == ["RECEIPT", "RECEIPT"]
    bundle = head_bundle(env).bundle
    assert [step.state for step in bundle.steps] == ["FAILED", "COMPLETED"]


# ---------------------------------------------------------------------------
# Coordinator refusals (nothing is written)
# ---------------------------------------------------------------------------


def refused(
    env: ProductEnv,
    match: str,
    error: type[Exception] = TaskClosureIneligible,
    **kw: Any,
) -> None:
    revision = task_revision(env)
    with pytest.raises(error, match=match):
        close(env, **kw)
    assert task_revision(env) == revision
    assert head_task(env).task.state in {"RUNNING", "RECOVERING"}


def test_run_must_be_terminal(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    refused(env, "Run is not terminal")


def test_every_step_must_be_terminal(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one")

    def end_early(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["run"].update(state="FAILED", finished_at=at(-40))

    rewrite_run(env, end_early)
    refused(env, "Step is not terminal")


def test_an_unknown_attempt_blocks_closure_until_it_is_reconciled(tmp_path: Path) -> None:
    from product_support import add_attempt, dispatch, make_plan

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    project(env, "attempt.one")

    def end_run_raw(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["steps"][0].update(state="FAILED", finished_at=at(-40))
        data["run"].update(state="FAILED", finished_at=at(-40))

    rewrite_run(env, end_run_raw)
    refused(env, "Attempt is not terminal")  # UNKNOWN, no reconciliation record


def test_run_state_must_equal_the_last_step_state(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one", END)

    def mismatch(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["run"].update(state="CANCELLED", finished_at=at(-40))

    rewrite_run(env, mismatch)
    refused(env, "differs from the last Step")


def test_an_attempt_must_match_its_own_settled_receipt(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one", END)
    end_run(env, "FAILED")
    rewrite_run(env, lambda d: d["attempts"][0].update(outcome="SUCCEEDED"))
    refused(env, "does not match its settled receipt")


def test_an_attempt_without_a_retained_invocation_blocks_closure(tmp_path: Path) -> None:
    from product_support import add_attempt

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)

    def finish(data: dict[str, Any]) -> None:
        restamp(data, at(-40))
        data["attempts"][0].update(outcome="FAILED", finished_at=at(-40), updated_at=at(-40))
        data["steps"][0].update(state="FAILED", finished_at=at(-40))
        data["run"].update(state="FAILED", finished_at=at(-40))

    rewrite_run(env, finish)
    refused(env, "no retained invocation")


def test_a_completed_run_needs_a_settled_succeeded_final_attempt(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    reconciled_attempt(env)

    def pretend_completed(data: dict[str, Any]) -> None:
        restamp(data, at(95))
        data["steps"][0].update(state="COMPLETED")
        data["run"].update(state="COMPLETED", finished_at=at(95))

    rewrite_run(env, pretend_completed)
    refused(env, "settled SUCCEEDED final Attempt")


def test_completed_run_needs_the_recorded_review_decision(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    end_run(env, "COMPLETED")
    refused(env, "review decision is not recorded")


def test_review_without_a_published_report_blocks_closure(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    record_review_decision(env, make_review(env, result_ref))
    end_run(env, "COMPLETED")
    refused(env, "no published user review report")


def test_report_that_differs_from_the_stored_decision_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref)
    record_review_decision(env, review)
    publish_report(env, make_report(env, review, actor_id="user.someone-else"))
    end_run(env, "COMPLETED")
    refused(env, "differs from the stored review decision", TaskClosureInconsistentEvidence)


def test_report_for_other_task_inputs_is_not_selected(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref)
    record_review_decision(env, review)
    from agent_harness.contracts.evaluation import UserReviewPlan

    other = UserReviewPlan(task_input_sha256="f" * 64)
    publish_report(env, make_report(env, review, plan=other, task_input_sha256="f" * 64))
    end_run(env, "COMPLETED")
    refused(env, "no published user review report")


def test_closure_reads_no_live_head_and_a_manual_commit_after_the_decision_is_harmless(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env, head_commit=COMMIT_A)
    # A manual commit moves the branch to COMMIT_B after the decision is stored; closure has no
    # branch input at all and completes from the stored facts.
    with pytest.raises(TypeError):
        close(env, current_head_commit_id=COMMIT_B)
    assert close(env).task_state == "COMPLETED"


def test_a_review_head_that_differs_from_the_result_head_is_inconsistent(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env, head_commit=COMMIT_B, end_run=True)  # the result records A
    refused(env, "differs from the head commit of the result", TaskClosureInconsistentEvidence)


def test_undeclared_run_artifact_blocks_closure(tmp_path: Path) -> None:
    from product_support import make_record

    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "FAILED")
    project(env, "attempt.one", END)
    end_run(env, "FAILED")
    record = make_record(env, "artifact.orphan", RESULT_BYTES, -55)
    env.content_store.save_artifact(record, RESULT_BYTES)
    rewrite_run(
        env, lambda d: d.update(artifacts=[*d["artifacts"], record.model_dump(mode="python")])
    )
    refused(env, "not declared by the Task")


def test_a_fixture_task_is_not_closed_by_the_product_coordinator(tmp_path: Path) -> None:
    env = make_env(tmp_path, task_runner_kind="FIXTURE")
    with pytest.raises(TaskClosureIneligible, match="not a PRODUCT Task"):
        close(env)


def test_the_fixture_coordinator_refuses_a_product_task(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env)
    revision = task_revision(env)
    with pytest.raises(TaskClosureError):
        close_task(env.key, **env.closer(), fixture_test_only=True)
    assert task_revision(env) == revision and head_task(env).task.state == "RUNNING"


def test_invalid_key_is_rejected_before_any_store_call() -> None:
    from agent_harness.state import TaskKey

    arguments: dict[str, Any] = {
        "task_store": None,
        "execution_store": None,
        "invocation_history": None,
        "content_store": None,
    }
    with pytest.raises(TypeError):
        close_product_task("task.product", **arguments)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        close_task_for_runner_kind("task.product", **arguments)  # type: ignore[arg-type]
    assert TaskKey.model_fields  # the key model is the only accepted identity


# ---------------------------------------------------------------------------
# Selection by runner kind
# ---------------------------------------------------------------------------


def test_dispatcher_selects_the_product_rules(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env)
    closure = close_task_for_runner_kind(env.key, **env.closer())
    assert closure.task_state == "COMPLETED" and head_task(env).closure is not None


def test_dispatcher_keeps_the_fixture_rules_and_their_gate(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    arguments = chain.closer()
    arguments.pop("fixture_test_only")
    with pytest.raises(EvaluationValidationError):
        close_task_for_runner_kind(chain.env.key, **arguments)
    closure = close_task_for_runner_kind(chain.env.key, **arguments, fixture_test_only=True)
    assert closure.task_state == "COMPLETED"
    evidence = chain.head().closure
    assert evidence is not None and evidence.product is None and evidence.attempt_id is not None


# ---------------------------------------------------------------------------
# Journal bindings (direct writes, bypassing the coordinator)
# ---------------------------------------------------------------------------


def closing_request_parts(env: ProductEnv) -> tuple[Any, Any]:
    """The head and a valid closure evidence of a ready COMPLETED Task (nothing written)."""
    closure = close_product_task(env.key, **env.closer())
    return head_task(env), closure.evidence


def ready_open_task(tmp_path: Path) -> tuple[ProductEnv, Any]:
    """A ready Task plus the closure evidence the coordinator would write, on a twin store."""
    env = make_env(tmp_path / "source")
    build_completed_ready(env)
    twin = make_env(tmp_path / "twin")
    build_completed_ready(twin)
    _, evidence = closing_request_parts(env)
    return twin, evidence


def write_close(env: ProductEnv, evidence: Any, state: str = "COMPLETED", **kw: Any) -> Any:
    head = head_task(env)
    return write_task(
        env,
        state=state,
        updated_at=max(head.task.updated_at, head_bundle(env).bundle.run.updated_at),
        finished_at=max(head.task.updated_at, head_bundle(env).bundle.run.updated_at),
        closure=evidence,
        reason="Close.",
        **kw,
    )


def test_journal_accepts_the_coordinators_evidence_on_a_twin_store(tmp_path: Path) -> None:
    twin, evidence = ready_open_task(tmp_path)
    receipt = write_close(twin, evidence)
    assert receipt.stored.task.state == "COMPLETED"


def test_journal_rejects_attempt_evidence_that_differs_from_the_run(tmp_path: Path) -> None:
    twin, evidence = ready_open_task(tmp_path)
    (attempt,) = evidence.product.attempts
    reconciled = ProductAttemptEvidence(attempt_id=attempt.attempt_id, basis="RECONCILED")
    wrong_fingerprint = ProductAttemptEvidence(
        attempt_id=attempt.attempt_id, basis="RECEIPT", invocation_fingerprint="0" * 64
    )
    for claim in (
        ProductClosureEvidence(attempts=(reconciled,)),
        ProductClosureEvidence(attempts=(wrong_fingerprint,)),
        ProductClosureEvidence(attempts=()),
        ProductClosureEvidence(attempts=(attempt, attempt)),
    ):
        forged = evidence.model_copy(update={"product": claim})
        revision = task_revision(twin)
        with pytest.raises(TaskStoreConflict, match="Attempt evidence does not match"):
            write_close(twin, forged)
        assert task_revision(twin) == revision


def test_journal_rejects_the_fixture_evidence_form_for_a_product_task(tmp_path: Path) -> None:
    twin, evidence = ready_open_task(tmp_path)
    fixture_form = evidence.model_copy(
        update={"product": None, "attempt_id": "attempt.one", "invocation_fingerprint": "1" * 64}
    )
    with pytest.raises(TaskStoreConflict, match="form does not match"):
        write_close(twin, fixture_form)


def test_journal_rejects_the_product_evidence_form_for_a_fixture_task(tmp_path: Path) -> None:
    env = make_env(tmp_path, task_runner_kind="FIXTURE")
    evidence = _any_product_evidence()
    with pytest.raises(TaskStoreConflict, match="form does not match"):
        write_task(
            env,
            state="FAILED",
            updated_at=at(5),
            finished_at=at(5),
            closure=evidence,
            reason="Close.",
        )


def _any_product_evidence() -> Any:
    from agent_harness.state import TaskClosureEvidence

    return TaskClosureEvidence(
        run_storage_revision=1,
        run_state="FAILED",
        product=ProductClosureEvidence(attempts=()),
    )


def test_evaluation_and_review_go_together_for_a_product_closure(tmp_path: Path) -> None:
    twin, evidence = ready_open_task(tmp_path)
    without_evaluation = evidence.model_copy(update={"evaluation": None})
    with pytest.raises(TaskStoreConflict, match="go together"):
        write_close(twin, without_evaluation, state="FAILED")


def test_journal_rejects_a_report_that_differs_from_the_stored_decision(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref)
    record_review_decision(env, review)
    publish_report(env, make_report(env, review, head_commit_id=COMMIT_B))
    end_run(env, "COMPLETED")
    # Build the claim the way the coordinator would, from the (mismatching) report bytes.
    stored = head_task(env)
    run = head_bundle(env)
    report_ref = stored.task.validation_artifact_refs[-1]
    record = next(
        item for item in run.bundle.artifacts if item.artifact_id == report_ref.artifact_id
    )
    from agent_harness.state import TaskClosureEvaluation, TaskClosureEvidence
    from agent_harness.state.tasks import derive_product_attempt_evidence

    attempts = derive_product_attempt_evidence(
        run.bundle,
        lambda scope, attempt_id: env.invocation_store.get_invocation_for_attempt(
            scope, attempt_id
        ),
    )
    claim = TaskClosureEvidence(
        run_storage_revision=run.storage_revision,
        run_state="COMPLETED",
        evaluation=TaskClosureEvaluation(
            report_ref=report_ref,
            report_sha256=record.content_sha256,
            plan_sha256=env.plan_pin,
            outcome="PASSED",
        ),
        product=ProductClosureEvidence(attempts=attempts),
    )
    with pytest.raises(TaskStoreConflict, match="does not match the stored review decision"):
        write_close(env, claim)


# ---------------------------------------------------------------------------
# The stored review decision ("dispatch forbidden")
# ---------------------------------------------------------------------------


def waiting_env(tmp_path: Path) -> tuple[ProductEnv, Any]:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one", END)  # a review judges completed work: the Step is COMPLETED
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await review.")
    return env, make_review(env, result_ref)


def test_review_is_recorded_by_a_waiting_for_approval_write_then_survives_resume(
    tmp_path: Path,
) -> None:
    env, review = waiting_env(tmp_path)
    receipt = write_task(env, updated_at=at(41), review=review, reason="Record the decision.")
    assert receipt.stored.review == review and receipt.stored.task.state == "WAITING_FOR_APPROVAL"
    write_task(env, state="RUNNING", updated_at=at(42), reason="Resume.")
    reopened = env.reopen_tasks().get_task(env.key)
    assert reopened is not None and reopened.review == review
    assert reopened.task.state == "RUNNING"
    assert reopened.review is not None and reopened.review.dispatch_forbidden is True


def test_review_is_refused_outside_a_waiting_for_approval_write(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref)
    with pytest.raises(TaskStoreConflict, match="WAITING_FOR_APPROVAL write"):  # RUNNING same-state
        write_task(env, updated_at=at(41), review=review, reason="Too early.")
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(41), reason="Await review.")
    with pytest.raises(TaskStoreConflict, match="WAITING_FOR_APPROVAL write"):  # RUNNING transition
        write_task(env, state="RUNNING", updated_at=at(42), review=review, reason="Too late.")


def test_recorded_review_cannot_change_or_disappear(tmp_path: Path) -> None:
    env, review = waiting_env(tmp_path)
    write_task(env, updated_at=at(41), review=review, reason="Record the decision.")
    other = review.model_copy(update={"decision": "REJECTED"})
    with pytest.raises(TaskStoreConflict, match="cannot change or be removed"):
        write_task(env, state="RUNNING", updated_at=at(42), review=other, reason="Change.")
    with pytest.raises(TaskStoreConflict, match="cannot change or be removed"):
        write_task(env, state="RUNNING", updated_at=at(42), review=None, reason="Drop.")
    write_task(env, state="RUNNING", updated_at=at(42), reason="Resume.")


def test_review_rules_on_the_reviewed_result(tmp_path: Path) -> None:
    env, review = waiting_env(tmp_path)
    undeclared = review.model_copy(
        update={
            "result_artifact": review.result_artifact.model_copy(
                update={"artifact_id": "artifact.other"}
            )
        }
    )
    with pytest.raises(TaskStoreConflict, match="not a declared Task result"):
        write_task(env, updated_at=at(41), review=undeclared, reason="Undeclared result.")
    wrong_digest = review.model_copy(update={"result_artifact_sha256": "e" * 64})
    with pytest.raises(TaskReferenceError, match="does not match the result artifact"):
        write_task(env, updated_at=at(41), review=wrong_digest, reason="Wrong digest.")


def test_review_belongs_to_product_tasks_only(tmp_path: Path) -> None:
    env = make_env(tmp_path, task_runner_kind="FIXTURE")
    from product_support import make_record

    from agent_harness.contracts import ArtifactReference

    record = make_record(env, "artifact.result", RESULT_BYTES, -105)
    env.content_store.save_artifact(record, RESULT_BYTES)
    rewrite_run(
        env, lambda d: d.update(artifacts=[*d["artifacts"], record.model_dump(mode="python")])
    )
    reference = ArtifactReference(artifact_id="artifact.result", scope=env.scope)
    write_task(env, updated_at=at(10), result_artifact_refs=(reference,), reason="Declare.")
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(11), reason="Await review.")
    with pytest.raises(TaskStoreConflict, match="only a PRODUCT Task"):
        write_task(
            env,
            updated_at=at(12),
            review=make_review(env, reference),
            reason="Fixture Tasks have no review.",
        )


def test_restart_that_finds_the_stored_decision_closes_without_any_dispatch(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env)
    # "Restart": every in-memory store is reopened from its files.
    reopened = env.reopen_tasks()
    head = reopened.get_task(env.key)
    assert head is not None and head.review is not None and head.review.dispatch_forbidden
    rows_before = _invocation_rows(env)

    closure = close(env, task_store=reopened)

    assert closure.task_state == "COMPLETED"
    assert _invocation_rows(env) == rows_before  # no invocation was registered or dispatched


def _invocation_rows(env: ProductEnv) -> list[tuple[Any, ...]]:
    connection = sqlite3.connect(env.root / "invocations.sqlite")
    try:
        tables = [
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        return [
            (name, connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0])
            for name in sorted(tables)
        ]
    finally:
        connection.close()


def test_tampered_stored_closure_is_corruption_on_read(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    build_completed_ready(env)
    close(env)
    path = env.root / "tasks.sqlite"
    connection = sqlite3.connect(path)
    try:
        rows = connection.execute(
            "SELECT write_id, request_json, receipt_json FROM write_receipts"
        ).fetchall()
        write_id, request_json, receipt_json = rows[-1]
        assert '"basis":"RECEIPT"' in request_json
        connection.execute(
            "UPDATE write_receipts SET request_json=?, receipt_json=? WHERE write_id=?",
            (
                request_json.replace('"basis":"RECEIPT"', '"basis":"RECONCILED"'),
                receipt_json.replace('"basis":"RECEIPT"', '"basis":"RECONCILED"'),
                write_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(StorageCorruptionError):
        env.reopen_tasks().get_task(env.key)


# ---------------------------------------------------------------------------
# Generic publication compatibility
# ---------------------------------------------------------------------------


def test_generic_result_publication_accepts_a_product_run_with_a_checkpoint(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from product_support import make_record

    env = make_env(tmp_path)
    run_attempt(env, "attempt.one")
    project(env, "attempt.one")
    rewrite_run(env, lambda d: d["run"].update(checkpoint_ref="checkpoint.product"))
    record = make_record(env, "artifact.result", RESULT_BYTES, -45)
    publication = publish_result_artifact(
        record,
        RESULT_BYTES,
        task_key=env.key,
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
        invocation_history=env.invocation_store,
        clock=lambda: datetime(2030, 1, 1, tzinfo=UTC),
    )
    assert publication.category == "RESULT"
    assert head_task(env).task.result_artifact_refs == (publication.reference,)


def test_generic_publication_refuses_a_run_with_a_dispatched_attempt_without_a_receipt(
    tmp_path: Path,
) -> None:
    """Known limit for the runner slice: a reconciled crash Attempt blocks later publication."""
    from datetime import UTC, datetime

    from product_support import add_attempt, dispatch, make_plan, make_record

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    dispatch(env, make_plan(env, "attempt.one"))
    rewrite_run(env, lambda d: d["run"].update(checkpoint_ref="checkpoint.product"))
    with pytest.raises(ArtifactPublicationIneligible):
        publish_result_artifact(
            make_record(env, "artifact.result", RESULT_BYTES, -45),
            RESULT_BYTES,
            task_key=env.key,
            task_store=env.task_store,
            execution_store=env.execution_store,
            content_store=env.content_store,
            invocation_history=env.invocation_store,
            clock=lambda: datetime(2030, 1, 1, tzinfo=UTC),
        )


# ---------------------------------------------------------------------------
# The stored review never wedges the Task (review round 1, B1)
# ---------------------------------------------------------------------------


def stored_review_env(tmp_path: Path) -> ProductEnv:
    env, review = waiting_env(tmp_path)
    write_task(env, updated_at=at(41), review=review, reason="Record the decision.")
    write_task(env, state="RUNNING", updated_at=at(42), reason="Resume to close.")
    return env


def test_stored_review_forbids_cancel_switch_and_end_and_a_non_completed_run(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_projection import ProductProjectionIneligible

    env = stored_review_env(tmp_path)
    bundle_revision = head_bundle(env).storage_revision
    for decision in (StepDecision(kind="CANCEL"), switch_to("beta"), END):
        with pytest.raises(ProductProjectionIneligible, match="forbids a Step"):
            project(env, "attempt.one", decision)
    for state in ("FAILED", "CANCELLED"):
        with pytest.raises(ProductProjectionIneligible):
            end_run(env, state)
    assert head_bundle(env).storage_revision == bundle_revision

    end_run(env, "COMPLETED")  # the only Run end a stored review allows
    publish_report(env, make_report(env, head_task(env).review))  # type: ignore[arg-type]
    assert close(env).task_state == "COMPLETED"


def test_review_is_refused_unless_the_work_is_completed(tmp_path: Path) -> None:
    # Order (b): the Step is cancelled and the Run ended before the decision is stored.
    env = make_env(tmp_path / "cancelled")
    run_attempt(env, "attempt.one", "SUCCEEDED")
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    project(env, "attempt.one", StepDecision(kind="CANCEL"))
    end_run(env, "CANCELLED")
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(96), reason="Await review.")
    revision = task_revision(env)
    with pytest.raises(TaskStoreConflict, match="last Step COMPLETED"):
        write_task(env, updated_at=at(97), review=make_review(env, result_ref), reason="Late.")
    assert task_revision(env) == revision

    # A Step that is still open, a FAILED Step and an UNKNOWN Attempt are all refused.
    open_step = make_env(tmp_path / "open")
    run_attempt(open_step, "attempt.one", "SUCCEEDED")
    project(open_step, "attempt.one")  # CONTINUE: the Step is still RUNNING
    ref = publish_raw(open_step, "artifact.result", RESULT_BYTES, 30)
    write_task(open_step, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await.")
    with pytest.raises(TaskStoreConflict, match="last Step COMPLETED"):
        write_task(open_step, updated_at=at(41), review=make_review(open_step, ref), reason="x")

    failed = make_env(tmp_path / "failed")
    run_attempt(failed, "attempt.one", "FAILED")
    project(failed, "attempt.one", END)
    ref = publish_raw(failed, "artifact.result", RESULT_BYTES, 30)
    write_task(failed, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await.")
    with pytest.raises(TaskStoreConflict, match="last Step COMPLETED"):
        write_task(failed, updated_at=at(41), review=make_review(failed, ref), reason="x")

    ended = make_env(tmp_path / "ended")
    run_attempt(ended, "attempt.one", "SUCCEEDED")
    project(ended, "attempt.one", END)
    ref = publish_raw(ended, "artifact.result", RESULT_BYTES, 30)
    end_run(ended, "COMPLETED")
    write_task(ended, state="WAITING_FOR_APPROVAL", updated_at=at(96), reason="Await.")
    with pytest.raises(TaskStoreConflict, match="open Run"):
        write_task(ended, updated_at=at(97), review=make_review(ended, ref), reason="x")


def test_reconcile_is_refused_while_a_review_is_stored(tmp_path: Path) -> None:
    from agent_harness.core.product_projection import ProductProjectionIneligible

    env = stored_review_env(tmp_path)
    record = AttemptReconciliation(
        actor_kind="USER",
        actor_id="user.operator",
        decided_at=at(90),
        reason="Inspected.",
        workspace_commit_id=COMMIT_A,
    )
    with pytest.raises(ProductProjectionIneligible):
        reconcile_product_attempt(env.scope, "attempt.one", record, END, **env.ports())


def _outcome_scenario(tmp_path: Path, start: str, outcome: str, review: str | None) -> str:
    """Drive a fresh Task from `start` to `outcome`; return the closed Task state."""
    from product_support import set_task_state

    env = make_env(tmp_path)
    if start != "RUNNING":
        set_task_state(env, start)  # one legal hop out of RUNNING

    def resume(target: str = "RUNNING") -> None:
        if head_task(env).task.state != target:
            set_task_state(env, target)

    if review is not None:
        run_attempt(env, "attempt.one", "SUCCEEDED")
        project(env, "attempt.one", END)
        result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
        if start in {"WAITING_FOR_QUOTA"}:
            resume()
        if head_task(env).task.state != "WAITING_FOR_APPROVAL":
            set_task_state(env, "WAITING_FOR_APPROVAL")
        decision = make_review(env, result_ref, decision=review)
        write_task(env, updated_at=at(41), review=decision, reason="Record the decision.")
        write_task(env, state="RUNNING", updated_at=at(42), reason="Resume to close.")
        publish_report(env, make_report(env, decision))
        end_run(env, "COMPLETED", seconds=70)
        return close(env).task_state
    if outcome == "FAILED":
        run_attempt(env, "attempt.one", "FAILED")
        project(env, "attempt.one", StepDecision(kind="END", end_reason="LIMIT_REACHED"))
        end_run(env, "FAILED", end_reason="LIMIT_REACHED")
    else:
        run_attempt(env, "attempt.one", "CANCELLED")
        project(env, "attempt.one", END)
        end_run(env, "CANCELLED")
    if start == "RECOVERING":
        pass  # closing from RECOVERING is itself a legal transition
    else:
        resume()
    return close(env).task_state


@pytest.mark.parametrize(
    "start", ["RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"]
)
def test_every_terminal_outcome_is_reachable_from_every_open_state(
    tmp_path: Path, start: str
) -> None:
    # Without a review: FAILED and CANCELLED close from the Run outcome.
    assert _outcome_scenario(tmp_path / "failed", start, "FAILED", None) == "FAILED"
    assert _outcome_scenario(tmp_path / "cancelled", start, "CANCELLED", None) == "CANCELLED"
    # With a stored review: approval completes, rejection fails; neither can wedge.
    assert _outcome_scenario(tmp_path / "approved", start, "COMPLETED", "APPROVED") == "COMPLETED"
    assert _outcome_scenario(tmp_path / "rejected", start, "FAILED", "REJECTED") == "FAILED"


def test_completed_is_unreachable_without_a_review_and_cancel_with_one(tmp_path: Path) -> None:
    env = make_env(tmp_path / "no-review")
    run_attempt(env, "attempt.one", "SUCCEEDED")
    project(env, "attempt.one", END)
    end_run(env, "COMPLETED")
    refused(env, "review decision is not recorded")

    with_review = stored_review_env(tmp_path / "review")
    from agent_harness.core.product_projection import ProductProjectionIneligible

    with pytest.raises(ProductProjectionIneligible):
        end_run(with_review, "CANCELLED")
    assert head_task(with_review).task.state == "RUNNING"


def test_the_journal_rechecks_the_runner_confinement_precondition(tmp_path: Path) -> None:
    from product_support import (
        add_action,
        add_attempt,
        dispatch,
        journal_allow,
        live_intent,
        make_plan,
    )

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    plan = make_plan(env, "attempt.one")
    intent = live_intent(plan, "cmd")
    add_action(env, intent)
    dispatch(env, plan)
    journal_allow(env, plan, intent)
    project(env, "attempt.one")  # UNKNOWN

    # A RUNNER record written straight into the bundle, bypassing the projection precondition.
    record = AttemptReconciliation(
        actor_kind="RUNNER",
        actor_id="runner.product",
        decided_at=at(90),
        reason="Forged automatic record.",
        workspace_commit_id=COMMIT_A,
    )

    def forge(data: dict[str, Any]) -> None:
        restamp(data, at(90))
        data["attempts"][0].update(
            outcome="FAILED",
            finished_at=at(90),
            updated_at=at(90),
            reconciliation=record.model_dump(mode="python"),
        )
        data["steps"][0].update(state="FAILED", finished_at=at(90))
        data["run"].update(state="FAILED", finished_at=at(90))

    rewrite_run(env, forge)
    refused(env, "unconfined")
    forged = _any_product_evidence().model_copy(
        update={
            "run_storage_revision": head_bundle(env).storage_revision,
            "product": ProductClosureEvidence(
                attempts=(ProductAttemptEvidence(attempt_id="attempt.one", basis="RECONCILED"),)
            ),
        }
    )
    with pytest.raises(TaskReferenceError, match="unconfined"):
        write_task(
            env,
            state="FAILED",
            updated_at=at(90),
            finished_at=at(90),
            closure=forged,
            reason="Forged closure.",
        )


def test_planned_actions_with_an_unknown_outcome_count_in_the_precondition(
    tmp_path: Path,
) -> None:
    from product_support import add_action, add_attempt, dispatch, make_plan

    from agent_harness.contracts import ActionIntent
    from agent_harness.contracts.execution import ConfiningRule
    from agent_harness.core.product_projection import ProductProjectionIneligible
    from agent_harness.state import ProviderInvocationPlan

    env = make_env(tmp_path)
    add_attempt(env, "attempt.one", outcome="RUNNING", started=-60)
    base = make_plan(env, "attempt.one")
    intent = ActionIntent(
        action_id="action.planned",
        scope=env.scope,
        step_id="step.one",
        attempt_id="attempt.one",
        agent_id="agent.alpha",
        snapshot_id=env.config.snapshot_id,
        operation="fake.write",
        target="fixture-counter",
        arguments_json='{"amount":1}',
    )
    plan = ProviderInvocationPlan(
        request=base.request, actions=(intent,), live_actions="PROVIDER_REQUESTED"
    )
    add_action(env, intent)
    dispatch(env, plan)
    project(env, "attempt.one")

    def runner(rules: tuple[ConfiningRule, ...]) -> AttemptReconciliation:
        return AttemptReconciliation(
            actor_kind="RUNNER",
            actor_id="runner.product",
            decided_at=at(90),
            reason="Automatic.",
            workspace_commit_id=COMMIT_A,
            confining_rules=rules,
        )

    with pytest.raises(ProductProjectionIneligible, match="not confined"):
        reconcile_product_attempt(env.scope, "attempt.one", runner(()), END, **env.ports())
    rules = (ConfiningRule(action_id="action.planned", rule_id="rule.workspace-only"),)
    result = reconcile_product_attempt(env.scope, "attempt.one", runner(rules), END, **env.ports())
    assert result.status == "RECONCILED"
    end_run(env, "FAILED")
    assert close(env).task_state == "FAILED"


# ---------------------------------------------------------------------------
# The live head is checked once, when the decision is written
# ---------------------------------------------------------------------------


def waiting_result_env(tmp_path: Path) -> tuple[ProductEnv, Any]:
    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "SUCCEEDED")
    project(env, "attempt.one", END)
    ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await review.")
    return env, ref


def record(env: ProductEnv, ref: Any, head: str, decision: str = "APPROVED") -> Any:
    from agent_harness.core.product_closure import record_user_review

    return record_user_review(
        env.key,
        decision=decision,  # type: ignore[arg-type]
        actor_id="user.reviewer",
        decided_at=at(50),
        result_artifact=ref,
        current_head_commit_id=head,
        task_store=env.task_store,
        execution_store=env.execution_store,
        content_store=env.content_store,
    )


def test_a_commit_after_the_result_and_before_the_decision_refuses_the_review(
    tmp_path: Path,
) -> None:
    env, ref = waiting_result_env(tmp_path)
    revision = task_revision(env)
    with pytest.raises(TaskClosureIneligible, match="branch head moved"):
        record(env, ref, COMMIT_B)
    assert task_revision(env) == revision and head_task(env).review is None


def test_recorded_decision_pins_the_result_head_and_survives_a_later_commit(
    tmp_path: Path,
) -> None:
    env, ref = waiting_result_env(tmp_path)
    review = record(env, ref, COMMIT_A)
    assert review.head_commit_id == COMMIT_A and review.dispatch_forbidden is True
    assert head_task(env).review == review and head_task(env).task.state == "WAITING_FOR_APPROVAL"
    assert record(env, ref, COMMIT_A) == review  # an exact repeat returns the stored decision
    with pytest.raises(TaskClosureConflict):
        record(env, ref, COMMIT_A, decision="REJECTED")
    # A manual commit now moves the branch; nothing in the closure path reads it.
    write_task(env, state="RUNNING", updated_at=at(52), reason="Resume to close.")
    publish_report(env, make_report(env, review))
    end_run(env, "COMPLETED", seconds=70)
    assert close(env).task_state == "COMPLETED"


def test_record_user_review_refusals(tmp_path: Path) -> None:
    from agent_harness.contracts import ArtifactReference

    env = make_env(tmp_path)
    run_attempt(env, "attempt.one", "SUCCEEDED")
    project(env, "attempt.one", END)
    ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    with pytest.raises(TaskClosureIneligible, match="not waiting"):
        record(env, ref, COMMIT_A)  # the Task is RUNNING
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await review.")
    other = ArtifactReference(artifact_id="artifact.other", scope=env.scope)
    with pytest.raises(TaskClosureIneligible, match="declared Task result"):
        record(env, other, COMMIT_A)

    bad = make_env(tmp_path / "bad")
    run_attempt(bad, "attempt.one", "SUCCEEDED")
    project(bad, "attempt.one", END)
    not_a_report = publish_raw(bad, "artifact.result", b"free text, no commit recorded\n", 30)
    write_task(bad, state="WAITING_FOR_APPROVAL", updated_at=at(40), reason="Await review.")
    with pytest.raises(TaskClosureInconsistentEvidence, match="change report"):
        record(bad, not_a_report, COMMIT_A)
    assert head_task(bad).review is None


def test_journal_rejects_a_closure_whose_review_head_differs_from_the_result(
    tmp_path: Path,
) -> None:
    env, ref = waiting_result_env(tmp_path)
    review = make_review(env, ref, head_commit=COMMIT_B)  # raw: bypasses record_user_review
    write_task(env, updated_at=at(41), review=review, reason="Record the decision.")
    write_task(env, state="RUNNING", updated_at=at(42), reason="Resume.")
    publish_report(env, make_report(env, review))
    end_run(env, "COMPLETED", seconds=70)
    run = head_bundle(env)
    stored = head_task(env)
    from agent_harness.state import TaskClosureEvaluation, TaskClosureEvidence
    from agent_harness.state.tasks import derive_product_attempt_evidence

    report_ref = stored.task.validation_artifact_refs[-1]
    record_ = next(a for a in run.bundle.artifacts if a.artifact_id == report_ref.artifact_id)
    claim = TaskClosureEvidence(
        run_storage_revision=run.storage_revision,
        run_state="COMPLETED",
        evaluation=TaskClosureEvaluation(
            report_ref=report_ref,
            report_sha256=record_.content_sha256,
            plan_sha256=env.plan_pin,
            outcome="PASSED",
        ),
        product=ProductClosureEvidence(
            attempts=derive_product_attempt_evidence(
                run.bundle,
                lambda scope, attempt_id: env.invocation_store.get_invocation_for_attempt(
                    scope, attempt_id
                ),
            )
        ),
    )
    with pytest.raises(TaskStoreConflict, match="differs from the result's head commit"):
        write_close(env, claim)
