"""Runner kind, product evaluation variant, review fact and closure evidence contracts (M2-03d2).

The PINNED_* digests of existing FIXTURE records were produced on develop 09eac48, before any of
these fields existed, from the builders below; they must never change. The NEW_* digests pin the
new additive shapes themselves.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any

import pytest
from product_support import COMMIT_A, at, make_config, make_task
from pydantic import ValidationError
from test_run_terminal_projection import (
    BASE,
    build_bundle,
)
from test_run_terminal_projection import (
    make_config as fixture_config,
)
from test_run_terminal_projection import (
    make_journal_task as fixture_task,
)

from agent_harness.contracts import ArtifactReference, RunScope
from agent_harness.contracts.evaluation import (
    ArtifactCriterionResult,
    ArtifactExpectation,
    EvaluationValidationError,
    FixtureEvaluationPlan,
    TaskEvaluationReport,
    UserReviewPlan,
    UserReviewReport,
    decode_evaluation_report,
    decode_review_report,
    encode_evaluation_report,
    encode_review_report,
    product_task_input_sha256,
    task_evaluation_input_sha256,
)
from agent_harness.contracts.execution import (
    AttemptReconciliation,
    ConfiningRule,
    TaskRecord,
)
from agent_harness.state import (
    StoredTaskRecord,
    TaskClosureEvaluation,
    TaskClosureEvidence,
    TaskWriteReceipt,
    TaskWriteRequest,
)
from agent_harness.state.tasks import (
    ProductAttemptEvidence,
    ProductClosureEvidence,
    TaskReviewDecision,
)

PINNED_TASK_PENDING = "024677a65fabba2154c1aa8dee8f26d630b13c64900e0ad45ea760c2fe25b6f0"
PINNED_TASK_COMPLETED = "ffa5c38a43e2ac8241f1c6814828a57db410687019915cd7fbf36ba84c62db3b"
PINNED_INPUT_DIGEST = "655d843e2426f61cb204383cae44d9138e83d6047ffdc67b9df661cd406bc34d"
PINNED_BUNDLE = "9191545ce1dc8b17ec3b5839ad33b194f7b30da277a5318ca3151f2272bdede2"
PINNED_CLOSURE = "93474c29b4b3ea62bd1a05f29e327359915000673cf7b5cec00ba224b2440c8c"
PINNED_REQUEST_CLOSURE = "7c9ea6d37913a5a66dc44fee697d72592fd99e23a1579ca1e1e1247f1b49a175"
PINNED_REQUEST_PLAIN = "f6fbce3038209ddfdb444dae85add6d382e8db48f97b3ffca45415409761b501"
PINNED_RECEIPT = "cd8ba10be2562fdc9ec447ac52858b779f23b0d42d0ea5ecf6956990982a216c"
PINNED_PLAN = "910594bca333f0bf6a1658c14fcd55d1cc0fc67f7b98fb86e9ef3a2e0bcf6917"
PINNED_REPORT_BYTES = "548099fb0d9d257b149e5db4dd4fedb3c0f0588e10c9daa9a84b1f805f7d6ace"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


SCOPE = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.publish")
RESULT_REF = ArtifactReference(artifact_id="artifact.result", scope=SCOPE)
REPORT_REF = ArtifactReference(artifact_id="artifact.report", scope=SCOPE)


def fixture_records() -> dict[str, Any]:
    """The same fixture records the PINNED_* digests were produced from."""
    config = fixture_config()
    pending = fixture_task(config)
    done = pending.model_copy(
        update={
            "state": "COMPLETED",
            "updated_at": BASE + timedelta(minutes=5),
            "finished_at": BASE + timedelta(minutes=5),
            "result_artifact_refs": (RESULT_REF,),
            "validation_artifact_refs": (REPORT_REF,),
        }
    )
    evaluation = TaskClosureEvaluation(
        report_ref=REPORT_REF, report_sha256="a" * 64, plan_sha256="b" * 64, outcome="PASSED"
    )
    closure = TaskClosureEvidence(
        run_storage_revision=3,
        run_state="COMPLETED",
        attempt_id="attempt.publish",
        invocation_fingerprint="c" * 64,
        evaluation=evaluation,
    )
    request = TaskWriteRequest(
        write_id="write.pin",
        task=done,
        current_run=SCOPE,
        evaluation_plan_sha256="b" * 64,
        closure=closure,
        reason="Pinned closure.",
        expected_revision=2,
    )
    plain = TaskWriteRequest(
        write_id="write.pin2",
        task=pending,
        evaluation_plan_sha256="b" * 64,
        reason="Pinned create.",
    )
    stored = StoredTaskRecord(
        storage_revision=3,
        task=done,
        current_run=SCOPE,
        evaluation_plan_sha256="b" * 64,
        closure=closure,
    )
    receipt = TaskWriteReceipt(
        write_id="write.pin",
        stored=stored,
        reason="Pinned closure.",
        committed_at=BASE + timedelta(minutes=6),
    )
    expectation = ArtifactExpectation(
        criterion_index=0, reference=RESULT_REF, expected_sha256="d" * 64, expected_byte_count=5
    )
    plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(done),
        expectations=(expectation,),
    )
    report = TaskEvaluationReport(
        project_id=SCOPE.project_id,
        task_id=SCOPE.task_id,
        snapshot_id=config.snapshot_id,
        task_input_sha256=plan.task_input_sha256,
        plan=plan,
        results=(
            ArtifactCriterionResult(
                expectation=expectation, actual_sha256="d" * 64, actual_byte_count=5
            ),
        ),
        evaluated_at=BASE + timedelta(minutes=4),
    )
    return {
        "pending": pending,
        "done": done,
        "bundle": build_bundle(config, SCOPE, checkpoint=True),
        "closure": closure,
        "request": request,
        "plain": plain,
        "receipt": receipt,
        "plan": plan,
        "report": report,
    }


# ---------------------------------------------------------------------------
# Cross-version pins: existing FIXTURE records are byte-identical
# ---------------------------------------------------------------------------


def test_fixture_records_keep_their_pre_runner_kind_digests() -> None:
    records = fixture_records()
    assert sha(records["pending"].model_dump_json()) == PINNED_TASK_PENDING
    assert sha(records["done"].model_dump_json()) == PINNED_TASK_COMPLETED
    assert task_evaluation_input_sha256(records["done"]) == PINNED_INPUT_DIGEST
    assert sha(records["bundle"].model_dump_json()) == PINNED_BUNDLE
    assert sha(records["closure"].model_dump_json()) == PINNED_CLOSURE
    assert sha(records["request"].model_dump_json()) == PINNED_REQUEST_CLOSURE
    assert sha(records["plain"].model_dump_json()) == PINNED_REQUEST_PLAIN
    assert sha(records["receipt"].model_dump_json()) == PINNED_RECEIPT
    assert records["plan"].plan_sha256 == PINNED_PLAN
    assert hashlib.sha256(encode_evaluation_report(records["report"])).hexdigest() == (
        PINNED_REPORT_BYTES
    )


def test_fixture_json_carries_none_of_the_new_keys() -> None:
    records = fixture_records()
    text = records["receipt"].model_dump_json() + records["bundle"].model_dump_json()
    for key in (
        "runner_kind",
        "review",
        "product",
        "end_reason",
        "reconciliation",
        "developer_tool_policy_sha256",
    ):
        assert f'"{key}"' not in text
    assert records["closure"].model_dump(mode="python").keys() == {
        "schema_version",
        "run_storage_revision",
        "run_state",
        "attempt_id",
        "invocation_fingerprint",
        "evaluation",
    }


def test_the_pins_survive_a_json_round_trip() -> None:
    records = fixture_records()
    for name in ("pending", "done", "bundle", "closure", "request", "receipt"):
        item = records[name]
        again = type(item).model_validate_json(item.model_dump_json())
        assert again == item and again.model_dump_json() == item.model_dump_json()


# ---------------------------------------------------------------------------
# Runner kind
# ---------------------------------------------------------------------------


def test_runner_kind_defaults_to_fixture_and_is_omitted() -> None:
    task = fixture_task(fixture_config())
    assert task.runner_kind == "FIXTURE"
    assert "runner_kind" not in task.model_dump(mode="python")
    assert "runner_kind" not in json.loads(task.model_dump_json())
    explicit = TaskRecord.model_validate(
        {**task.model_dump(mode="python"), "runner_kind": "FIXTURE"}
    )
    assert explicit == task and explicit.model_dump_json() == task.model_dump_json()


def test_product_runner_kind_is_serialized_and_round_trips() -> None:
    task = make_task(make_config())
    assert task.runner_kind == "PRODUCT"
    data = json.loads(task.model_dump_json())
    assert data["runner_kind"] == "PRODUCT"
    assert TaskRecord.model_validate_json(task.model_dump_json()) == task
    assert sha(task.model_dump_json()) == NEW_PRODUCT_TASK


@pytest.mark.parametrize("value", ["fixture", "RUNTIME", "", None, 1, True])
def test_unknown_runner_kinds_are_rejected(value: object) -> None:
    data = fixture_task(fixture_config()).model_dump(mode="python")
    data["runner_kind"] = value
    with pytest.raises(ValidationError):
        TaskRecord.model_validate(data)


def test_runner_kind_enters_the_fixture_input_digest_only_when_product() -> None:
    fixture = fixture_task(fixture_config())
    product = TaskRecord.model_validate(
        {**fixture.model_dump(mode="python"), "runner_kind": "PRODUCT"}
    )
    assert task_evaluation_input_sha256(fixture) != task_evaluation_input_sha256(product)


# ---------------------------------------------------------------------------
# Product evaluation variant
# ---------------------------------------------------------------------------


def review_report(**changes: Any) -> UserReviewReport:
    task = make_task(make_config())
    digest = product_task_input_sha256(task)
    values: dict[str, Any] = {
        "project_id": task.project_id,
        "task_id": task.task_id,
        "snapshot_id": task.snapshot_id,
        "task_input_sha256": digest,
        "plan": UserReviewPlan(task_input_sha256=digest),
        "decision": "APPROVED",
        "actor_id": "user.reviewer",
        "decided_at": at(50),
        "result_artifact": ArtifactReference(
            artifact_id="artifact.result",
            scope=RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.product"),
        ),
        "result_artifact_sha256": "5" * 64,
        "head_commit_id": COMMIT_A,
    }
    values.update(changes)
    return UserReviewReport.model_validate(values)


def test_product_input_digest_ignores_references_and_lifecycle() -> None:
    task = make_task(make_config())
    with_refs = task.model_copy(
        update={
            "state": "RUNNING",
            "updated_at": at(9),
            "result_artifact_refs": (RESULT_REF,),
            "validation_artifact_refs": (REPORT_REF,),
        }
    )
    assert product_task_input_sha256(task) == product_task_input_sha256(with_refs)
    assert product_task_input_sha256(task) == NEW_PRODUCT_INPUT
    other_goal = task.model_copy(update={"goal": "A different goal."})
    assert product_task_input_sha256(other_goal) != product_task_input_sha256(task)


def test_product_input_digest_requires_a_product_task() -> None:
    with pytest.raises(EvaluationValidationError):
        product_task_input_sha256(fixture_task(fixture_config()))


def test_user_review_plan_digest_is_pinned_and_kind_exact() -> None:
    plan = UserReviewPlan(task_input_sha256="a" * 64)
    assert plan.plan_sha256 == NEW_PLAN
    with pytest.raises(ValidationError):
        UserReviewPlan.model_validate(
            {"evaluator_kind": "REVIEWER_ROLE", "task_input_sha256": "a" * 64}
        )


def test_review_report_bytes_are_canonical_and_pinned() -> None:
    report = review_report()
    content = encode_review_report(report)
    assert hashlib.sha256(content).hexdigest() == NEW_REVIEW_BYTES
    assert content.isascii() and b" " not in content.replace(b"user", b"")
    assert decode_review_report(content) == report
    assert report.outcome == "PASSED" and review_report(decision="REJECTED").outcome == "FAILED"
    assert report.plan_sha256 == report.plan.plan_sha256


def test_review_report_decoding_is_strict() -> None:
    content = encode_review_report(review_report())
    with pytest.raises(ValueError):
        decode_review_report(content + b" ")  # not canonical
    with pytest.raises(ValueError):
        decode_review_report(content.replace(b"USER_REVIEW", b"REVIEWER_ROLE", 1))
    with pytest.raises(ValueError):
        decode_review_report(content.replace(b'"APPROVED"', b'"MAYBE"'))
    with pytest.raises(ValueError):
        decode_review_report(b'{"a":1,"a":2}')
    with pytest.raises(ValueError):
        decode_review_report(content[:-1])
    with pytest.raises(TypeError):
        decode_review_report("text")  # type: ignore[arg-type]


def test_review_and_fixture_report_bytes_never_decode_as_each_other() -> None:
    records = fixture_records()
    fixture_bytes = encode_evaluation_report(records["report"])
    review_bytes = encode_review_report(review_report())
    with pytest.raises(ValueError):
        decode_review_report(fixture_bytes)
    with pytest.raises(ValueError):
        decode_evaluation_report(review_bytes)


@pytest.mark.parametrize(
    "changes",
    [
        {"task_input_sha256": "9" * 64},  # differs from its plan
        {"head_commit_id": "ABC"},
        {"head_commit_id": "a" * 41},
        {"decision": "approved"},
        {"result_artifact_sha256": "xyz"},
        {
            "result_artifact": ArtifactReference(
                artifact_id="artifact.result",
                scope=RunScope(project_id="project.other", task_id="task.product", run_id="run.p"),
            )
        },
    ],
)
def test_review_report_rejects_inconsistent_values(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        review_report(**changes)


# ---------------------------------------------------------------------------
# The stored review fact and closure evidence forms
# ---------------------------------------------------------------------------


def review_fact(**changes: Any) -> TaskReviewDecision:
    values: dict[str, Any] = {
        "decision": "APPROVED",
        "actor_id": "user.reviewer",
        "decided_at": at(50),
        "result_artifact": RESULT_REF,
        "result_artifact_sha256": "5" * 64,
        "head_commit_id": COMMIT_A,
    }
    values.update(changes)
    return TaskReviewDecision.model_validate(values)


def test_review_fact_is_dispatch_forbidden_and_strict() -> None:
    fact = review_fact()
    assert fact.dispatch_forbidden is True
    assert json.loads(fact.model_dump_json())["dispatch_forbidden"] is True
    with pytest.raises(ValidationError):
        review_fact(dispatch_forbidden=False)
    with pytest.raises(ValidationError):
        review_fact(decision="DEFER")
    with pytest.raises(ValidationError):
        review_fact(head_commit_id="not-a-commit")


def test_task_head_with_and_without_the_review_fact_has_pinned_digests() -> None:
    records = fixture_records()
    pending = records["pending"]
    plain = records["plain"]
    # Without a review fact the journal request is byte-identical to the pre-review shape.
    assert "review" not in json.loads(plain.model_dump_json())
    assert sha(plain.model_dump_json()) == PINNED_REQUEST_PLAIN
    product = TaskRecord.model_validate(
        {
            **pending.model_dump(mode="python"),
            "runner_kind": "PRODUCT",
            "state": "WAITING_FOR_APPROVAL",
            "result_artifact_refs": (RESULT_REF,),
        }
    )
    with_review = TaskWriteRequest(
        write_id="write.review",
        task=product,
        current_run=SCOPE,
        evaluation_plan_sha256="b" * 64,
        reason="Record the decision.",
        expected_revision=4,
        review=review_fact(),
    )
    assert json.loads(with_review.model_dump_json())["review"]["dispatch_forbidden"] is True
    assert sha(with_review.model_dump_json()) == NEW_REQUEST_REVIEW
    stored = StoredTaskRecord(
        storage_revision=5,
        task=product,
        current_run=SCOPE,
        evaluation_plan_sha256="b" * 64,
        review=review_fact(),
    )
    assert sha(stored.model_dump_json()) == NEW_STORED_REVIEW
    assert StoredTaskRecord.model_validate_json(stored.model_dump_json()) == stored
    assert TaskWriteRequest.model_validate_json(with_review.model_dump_json()) == with_review


def test_closure_evidence_has_exactly_one_form() -> None:
    attempt = ProductAttemptEvidence(
        attempt_id="attempt.one", basis="RECEIPT", invocation_fingerprint="1" * 64
    )
    product = TaskClosureEvidence(
        run_storage_revision=4,
        run_state="COMPLETED",
        product=ProductClosureEvidence(attempts=(attempt,)),
    )
    data = json.loads(product.model_dump_json())
    assert "attempt_id" not in data and "invocation_fingerprint" not in data
    assert data["product"]["attempts"][0]["basis"] == "RECEIPT"
    assert sha(product.model_dump_json()) == NEW_PRODUCT_CLOSURE
    assert TaskClosureEvidence.model_validate_json(product.model_dump_json()) == product
    with pytest.raises(ValidationError):  # neither form
        TaskClosureEvidence(run_storage_revision=4, run_state="FAILED")
    with pytest.raises(ValidationError):  # half of the fixture form
        TaskClosureEvidence(run_storage_revision=4, run_state="FAILED", attempt_id="attempt.one")
    with pytest.raises(ValidationError):  # both forms
        TaskClosureEvidence(
            run_storage_revision=4,
            run_state="FAILED",
            attempt_id="attempt.one",
            invocation_fingerprint="1" * 64,
            product=ProductClosureEvidence(),
        )
    with pytest.raises(ValidationError):  # a receipt basis needs its fingerprint
        ProductAttemptEvidence(attempt_id="attempt.one", basis="RECEIPT")
    ProductAttemptEvidence(attempt_id="attempt.one", basis="RECONCILED")


# ---------------------------------------------------------------------------
# Step, Run and Attempt additions
# ---------------------------------------------------------------------------


def test_new_record_fields_are_omitted_when_absent_and_pinned_when_present() -> None:
    bundle = fixture_records()["bundle"]
    data = bundle.model_dump(mode="python")
    data["task"]["runner_kind"] = "PRODUCT"
    data["steps"][0].update(
        state="FAILED", finished_at=bundle.steps[0].updated_at, end_reason="QUOTA"
    )
    data["run"].update(
        state="FAILED", finished_at=bundle.run.updated_at, end_reason="LIMIT_REACHED"
    )
    reconciliation = AttemptReconciliation(
        actor_kind="RUNNER",
        actor_id="runner.product",
        decided_at=bundle.attempts[0].updated_at,
        reason="Workspace inspected after the crash.",
        workspace_commit_id=COMMIT_A,
        confining_rules=(ConfiningRule(action_id="action.publish", rule_id="rule.workspace"),),
    )
    data["attempts"][0].update(
        outcome="FAILED", finished_at=reconciliation.decided_at, reconciliation=reconciliation
    )
    from agent_harness.contracts import ExecutionBundle

    new = ExecutionBundle.model_validate(data)
    parsed = json.loads(new.model_dump_json())
    assert parsed["steps"][0]["end_reason"] == "QUOTA"
    assert parsed["run"]["end_reason"] == "LIMIT_REACHED"
    assert parsed["attempts"][0]["reconciliation"]["effects"] == "UNKNOWN"
    assert sha(new.model_dump_json()) == NEW_BUNDLE
    assert ExecutionBundle.model_validate_json(new.model_dump_json()) == new


def test_end_reason_and_reconciliation_validators() -> None:
    from agent_harness.contracts import AttemptRecord, RunRecord, StepRecord

    base = BASE
    with pytest.raises(ValidationError):
        StepRecord(
            step_id="step.a",
            scope=SCOPE,
            description="d",
            state="RUNNING",
            created_at=base,
            updated_at=base,
            end_reason="QUOTA",
        )
    with pytest.raises(ValidationError):
        RunRecord(
            scope=SCOPE,
            snapshot_id="snapshot.a",
            state="COMPLETED",
            created_at=base,
            updated_at=base,
            finished_at=base,
            end_reason="LIMIT_REACHED",
        )
    record = AttemptReconciliation(
        actor_kind="USER",
        actor_id="user.operator",
        decided_at=base + timedelta(seconds=5),
        reason="Inspected.",
        workspace_commit_id=COMMIT_A,
    )
    common: dict[str, Any] = {
        "attempt_id": "attempt.a",
        "scope": SCOPE,
        "step_id": "step.a",
        "agent_id": "agent.a",
        "provider_id": "provider.a",
        "profile_id": "profile.a",
        "attempt_number": 1,
        "created_at": base,
        "updated_at": base + timedelta(seconds=5),
        "reconciliation": record,
    }
    with pytest.raises(ValidationError):  # must be FAILED
        AttemptRecord(outcome="SUCCEEDED", started_at=base, finished_at=record.decided_at, **common)
    with pytest.raises(ValidationError):  # must finish at the decision time
        AttemptRecord(outcome="FAILED", finished_at=base + timedelta(seconds=4), **common)
    assert AttemptRecord(outcome="FAILED", finished_at=record.decided_at, **common).reconciliation


@pytest.mark.parametrize("commit", ["a" * 39, "A" * 40, "g" * 40, "", "a" * 41])
def test_reconciliation_needs_a_full_lowercase_commit_id(commit: str) -> None:
    with pytest.raises(ValidationError):
        AttemptReconciliation(
            actor_kind="USER",
            actor_id="user.operator",
            decided_at=BASE,
            reason="Inspected.",
            workspace_commit_id=commit,
        )
    AttemptReconciliation(
        actor_kind="USER",
        actor_id="user.operator",
        decided_at=BASE,
        reason="Inspected.",
        workspace_commit_id="c" * 64,
    )


NEW_PRODUCT_TASK = "af80555043d71b200b265eac2e55bf9b1fe2fe80790e751a5eedc412f40fd5b7"
NEW_PRODUCT_INPUT = "a8f7b47d3c818a8817e92e11dd9d04167aae9817ea3271e1592866c50fb7c856"
NEW_PLAN = "ea8034ef543951ad2b7bf32d308021d04d59b2b18ba580c0c071a9f0f4199059"
NEW_REVIEW_BYTES = "0ba3dadfb8f5ac35a37183561cc6d945168855ced1c47da1d07286525e42103a"
NEW_REQUEST_REVIEW = "c88e16a67c6162610fd0b8e963e7f106de7081f6281c0da6346bca470f6de996"
NEW_STORED_REVIEW = "abde902a1a26323f54427722c3a9dc0d503073c6a826d79b6e0ac93ba15361d9"
NEW_PRODUCT_CLOSURE = "19a286355e44e2df1054b7de8ab5495947809acc9c0ce298082595cf4f4da518"
NEW_BUNDLE = "8d27b86fa003b8e47a46f7bf9950deef8a0aa6e8d393f70fb976340bb8d0bbaf"


def change_report(**changes: Any) -> Any:
    from agent_harness.contracts.evaluation import ProductChangeReport

    values: dict[str, Any] = {
        "project_id": "project.product",
        "task_id": "task.product",
        "branch_name": "task/product",
        "base_commit_id": "0" * 40,
        "head_commit_id": COMMIT_A,
        "diff_stat": "1 file changed, 3 insertions(+)",
        "final_message": "Implemented the requested change.",
    }
    values.update(changes)
    return ProductChangeReport.model_validate(values)


def test_change_report_bytes_are_canonical_strict_and_pinned() -> None:
    from agent_harness.contracts.evaluation import decode_change_report, encode_change_report

    report = change_report()
    content = encode_change_report(report)
    assert hashlib.sha256(content).hexdigest() == NEW_CHANGE_REPORT_BYTES
    assert decode_change_report(content) == report
    for bad in (
        content + b" ",
        content[:-1],
        b'{"a":1,"a":2}',
        content.replace(b"PRODUCT_CHANGE_REPORT", b"OTHER"),
    ):
        with pytest.raises(ValueError):
            decode_change_report(bad)
    with pytest.raises(ValueError):
        decode_change_report(b"free text\n")
    with pytest.raises(ValidationError):
        change_report(head_commit_id="HEAD")
    with pytest.raises(ValidationError):
        change_report(branch_name="")


NEW_CHANGE_REPORT_BYTES = "c5aed0f0adb64e2f3f69ad2d84e823969a6e8f0ceca1f496474039ead6a33e63"
