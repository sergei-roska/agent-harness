"""Task closure of a PRODUCT Run from settled immutable facts and the user's review decision.

The fixture coordinator `core.task_closure.close_task` stays fixture-gated and one-Attempt;
this module applies the PRODUCT rules (every Step and Attempt terminal, each Attempt settled by
its own receipt or reconciled, the Run state equal to the last Step's, a settled final Attempt
and a PASSED, head-matching user review for COMPLETED) through the Task journal's own
verification. `close_task_for_runner_kind` selects the rule set from the Task's runner kind.
"""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.evaluation import (
    EvaluationValidationError,
    UserReviewReport,
    decode_change_report,
    decode_review_report,
    product_task_input_sha256,
)
from agent_harness.contracts.execution import TaskState
from agent_harness.core.task_closure import (
    TaskClosure,
    TaskClosureConflict,
    TaskClosureError,
    TaskClosureInconsistentEvidence,
    TaskClosureIneligible,
    close_task,
)
from agent_harness.state import (
    ArtifactContentStore,
    ExecutionStore,
    StorageCorruptionError,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskClosureEvaluation,
    TaskClosureEvidence,
    TaskKey,
    TaskReferenceError,
    TaskStore,
    TaskStoreConflict,
    TaskWriteRequest,
    read_verified_artifact,
    validate_task_write_receipt,
)
from agent_harness.state.invocations import ProviderInvocationHistory, ProviderInvocationRecord
from agent_harness.state.tasks import (
    ProductClosureEvidence,
    ProductRunViolation,
    TaskReviewDecision,
    derive_product_attempt_evidence,
)

_MAX_REPORT_BYTES = 1_048_576
_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_CLOSABLE_TASK_STATES = frozenset({"RUNNING", "RECOVERING"})
_REASON = "Task closed from verified terminal Run evidence."
_ENCODING = "agent-harness-product-task-closure-v1"


@dataclass(frozen=True)
class _Ports:
    task_store: TaskStore
    execution_store: ExecutionStore
    invocation_history: ProviderInvocationHistory
    content_store: ArtifactContentStore


@dataclass(frozen=True)
class _Selected:
    report: UserReviewReport
    reference: ArtifactReference
    record: ArtifactRecord


@dataclass(frozen=True)
class _Plan:
    request: TaskWriteRequest
    evidence: TaskClosureEvidence


def close_product_task(
    task_key: TaskKey,
    *,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    content_store: ArtifactContentStore,
) -> TaskClosure:
    """Close a PRODUCT Task whose Run is terminal, once, from verified immutable facts.

    Closure uses stored facts only: the review's pinned head commit must equal the head commit
    recorded in the published change report. The live branch head is checked once, when the
    decision is written (`record_user_review`), never at closure.
    """
    key = _validate_key(task_key)
    ports = _Ports(task_store, execution_store, invocation_history, content_store)

    # Advisory pass; nothing below this check has written yet.
    first = _assess(ports, key)
    if isinstance(first, TaskClosure):
        return first

    # Re-check on the exact head that becomes the CAS base (the M1-04h F1 rule).
    second = _assess(ports, key)
    if isinstance(second, TaskClosure):
        return second
    try:
        receipt = ports.task_store.write_task(second.request)
    except (TaskStoreConflict, TaskReferenceError) as error:
        raise TaskClosureConflict("Task closure write was rejected") from error
    validate_task_write_receipt(second.request, receipt)
    state = receipt.stored.task.state
    assert state in _TERMINAL_STATES
    return TaskClosure(
        key=key,
        status="CLOSED",
        task_state=state,  # type: ignore[arg-type]
        task_storage_revision=receipt.stored.storage_revision,
        evidence=second.evidence,
    )


def record_user_review(
    task_key: TaskKey,
    *,
    decision: Literal["APPROVED", "REJECTED"],
    actor_id: str,
    decided_at: datetime,
    result_artifact: ArtifactReference,
    current_head_commit_id: str,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
) -> TaskReviewDecision:
    """Store the user's review decision on a Task that waits for approval, once.

    This is the only place the live branch head matters: `current_head_commit_id`, read by the
    caller, must equal the head commit recorded in the published change report the user
    reviewed, otherwise a later commit has invalidated the pending review and nothing is
    written. The stored decision pins that head and the result digest; closure never reads
    the branch again. The journal verifies the rest (the Run holds completed work, the result is a
    declared Task result). An exact repeat returns the stored decision.
    """
    key = _validate_key(task_key)
    ports = _Ports(task_store, execution_store, _NoInvocations(), content_store)
    head = _load_task(ports, key)
    if head.task.runner_kind != "PRODUCT":
        raise TaskClosureIneligible("Task is not a PRODUCT Task")
    if head.task.state != "WAITING_FOR_APPROVAL" or head.current_run is None:
        raise TaskClosureIneligible("Task is not waiting for a review decision")
    if result_artifact not in head.task.result_artifact_refs:
        raise TaskClosureIneligible("the reviewed result is not a declared Task result")
    stored = _load_run(ports, head.current_run)
    record = next(
        (
            item
            for item in stored.bundle.artifacts
            if item.artifact_id == result_artifact.artifact_id
            and item.scope == result_artifact.scope
        ),
        None,
    )
    if record is None:
        raise TaskClosureIneligible("the reviewed result is not in the Run history")
    content = read_verified_artifact(result_artifact, execution_store, content_store)
    try:
        change = decode_change_report(content)
    except (TypeError, ValueError) as error:
        raise TaskClosureInconsistentEvidence(
            "the reviewed result is not a readable change report"
        ) from error
    if change.head_commit_id != current_head_commit_id:
        raise TaskClosureIneligible("the branch head moved after the result; review again")
    try:
        review = TaskReviewDecision(
            decision=decision,
            actor_id=actor_id,
            decided_at=decided_at,
            result_artifact=result_artifact,
            result_artifact_sha256=record.content_sha256,
            head_commit_id=change.head_commit_id,
        )
    except ValidationError as error:
        raise ValueError("the review decision is not valid") from error
    if head.review is not None:
        if head.review != review:
            raise TaskClosureConflict("a different review decision is already stored")
        return head.review
    data = head.task.model_dump(mode="python")
    data["updated_at"] = max(head.task.updated_at, decided_at)
    task = TaskRecord.model_validate(data)
    reason = "Review decision recorded."
    request = TaskWriteRequest(
        write_id="pv."
        + _digest32(
            {
                "encoding": _ENCODING,
                "key": head.key.model_dump(mode="json"),
                "review": review.model_dump(mode="json"),
                "expected_revision": head.storage_revision,
            }
        ),
        task=task,
        current_run=head.current_run,
        evaluation_plan_sha256=head.evaluation_plan_sha256,
        reason=reason,
        expected_revision=head.storage_revision,
        review=review,
    )
    try:
        receipt = task_store.write_task(request)
    except (TaskStoreConflict, TaskReferenceError) as error:
        raise TaskClosureConflict("review decision write was rejected") from error
    validate_task_write_receipt(request, receipt)
    assert receipt.stored.review is not None
    return receipt.stored.review


class _NoInvocations:
    """Invocation port placeholder for operations that never read an Attempt."""

    def get_invocation_for_attempt(self, scope: RunScope, attempt_id: str) -> None:
        raise AssertionError("review recording reads no invocation")


def _digest32(payload: object) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    return base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii").rstrip("=").lower()


def close_task_for_runner_kind(
    task_key: TaskKey,
    *,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    content_store: ArtifactContentStore,
    fixture_test_only: bool = False,
) -> TaskClosure:
    """Close a Task by the rule set of its runner kind: FIXTURE or PRODUCT."""
    key = _validate_key(task_key)
    head = _load_task(_Ports(task_store, execution_store, invocation_history, content_store), key)
    if head.task.runner_kind == "PRODUCT":
        return close_product_task(
            key,
            task_store=task_store,
            execution_store=execution_store,
            invocation_history=invocation_history,
            content_store=content_store,
        )
    return close_task(
        key,
        task_store=task_store,
        execution_store=execution_store,
        invocation_history=invocation_history,
        content_store=content_store,
        fixture_test_only=fixture_test_only,
    )


def _validate_key(task_key: TaskKey) -> TaskKey:
    if not isinstance(task_key, TaskKey):
        raise TypeError("task_key must be a TaskKey")
    try:
        return TaskKey.model_validate_json(task_key.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("task_key is not a valid TaskKey") from error


def _load_task(ports: _Ports, key: TaskKey) -> StoredTaskRecord:
    head = ports.task_store.get_task(key)
    if head is None:
        raise TaskClosureIneligible("Task does not exist")
    if not isinstance(head, StoredTaskRecord) or head.key != key:
        raise StorageCorruptionError("Task store returned a mismatched Task head")
    return head


def _assess(ports: _Ports, key: TaskKey) -> _Plan | TaskClosure:
    head = _load_task(ports, key)
    if head.task.runner_kind != "PRODUCT":
        raise TaskClosureIneligible("Task is not a PRODUCT Task")
    if head.task.state in _TERMINAL_STATES:
        return _observe_closed(ports, key, head)

    if head.task.state not in _CLOSABLE_TASK_STATES:
        raise TaskClosureIneligible("Task state does not permit closure")
    if head.current_run is None:
        raise TaskClosureIneligible("Task has no selected Run")

    stored = _load_run(ports, head.current_run)
    attempts = _derive_attempts(ports, stored.bundle)
    state, evidence = _derive(ports, head, stored, attempts, recompute=True)
    run = stored.bundle.run

    finished = max(head.task.updated_at, run.updated_at)
    try:
        data = head.task.model_dump(mode="python")
        data.update(state=state, updated_at=finished, finished_at=finished)
        closed = TaskRecord.model_validate(data)
    except (ValidationError, ValueError) as error:
        raise TaskClosureInconsistentEvidence(
            "closure cannot form a valid terminal Task"
        ) from error
    _verify_closing_diff(head.task, closed)
    request = TaskWriteRequest(
        write_id=_write_id(head, closed, evidence),
        task=closed,
        current_run=head.current_run,
        evaluation_plan_sha256=head.evaluation_plan_sha256,
        closure=evidence,
        reason=_REASON,
        expected_revision=head.storage_revision,
        review=head.review,
    )
    return _Plan(request=request, evidence=evidence)


def _observe_closed(ports: _Ports, key: TaskKey, head: StoredTaskRecord) -> TaskClosure:
    """A terminal head is the fixed point only if current facts derive its closure."""
    closure = head.closure
    if closure is None or head.current_run is None:
        raise TaskClosureIneligible("Task is terminal without closure evidence")
    stored = _load_run(ports, head.current_run)
    if stored.storage_revision != closure.run_storage_revision:
        raise TaskClosureIneligible("Run head is not the revision pinned by the closure")
    previous = ports.task_store.get_task_revision(key, head.storage_revision - 1)
    if previous is None:
        raise TaskClosureIneligible("the Task revision before the closing one is missing")
    before = previous.stored
    if before.task.state not in _CLOSABLE_TASK_STATES or before.current_run != head.current_run:
        raise TaskClosureIneligible("the Task revision before the closing one is not open")
    attempts = _derive_attempts(ports, stored.bundle)
    state, derived = _derive(ports, before, stored, attempts, recompute=False)
    if derived != closure or state != head.task.state:
        raise TaskClosureIneligible("terminal Task does not match the current closure facts")
    return TaskClosure(
        key=key,
        status="ALREADY_CLOSED",
        task_state=state,  # type: ignore[arg-type]
        task_storage_revision=head.storage_revision,
        evidence=closure,
    )


def _load_run(ports: _Ports, scope: RunScope) -> StoredExecutionBundle:
    stored = ports.execution_store.get_run_bundle(scope)
    if stored is None:
        raise TaskClosureIneligible("selected Run has no execution bundle")
    if not isinstance(stored, StoredExecutionBundle) or stored.scope != scope:
        raise StorageCorruptionError("execution store returned a mismatched Run bundle")
    return stored


def _derive_attempts(ports: _Ports, bundle: ExecutionBundle) -> ProductClosureEvidence:
    def lookup(scope: RunScope, attempt_id: str) -> ProviderInvocationRecord | None:
        invocation = ports.invocation_history.get_invocation_for_attempt(scope, attempt_id)
        if invocation is not None and (
            not isinstance(invocation, ProviderInvocationRecord)
            or invocation.plan.request.scope != scope
            or invocation.plan.request.attempt_id != attempt_id
        ):
            raise StorageCorruptionError("invocation history returned a mismatched record")
        return invocation

    try:
        live = getattr(ports.invocation_history, "get_live_actions_for_attempt", None)
        return ProductClosureEvidence(
            attempts=derive_product_attempt_evidence(bundle, lookup, live)
        )
    except ProductRunViolation as error:
        raise TaskClosureIneligible(str(error)) from error


def _derive(
    ports: _Ports,
    head: StoredTaskRecord,
    stored: StoredExecutionBundle,
    attempts: ProductClosureEvidence,
    *,
    recompute: bool,
) -> tuple[TaskState, TaskClosureEvidence]:
    """Derive the Task state and closure evidence from the Task, the Run head and the review."""
    task = head.task
    bundle = stored.bundle
    run_state = bundle.run.state
    if run_state != "COMPLETED" and run_state != "FAILED" and run_state != "CANCELLED":
        raise TaskClosureIneligible("Run is not terminal; end it first")

    # Every Run artifact is declared by the Task.
    declared = (*task.result_artifact_refs, *task.validation_artifact_refs)
    for artifact in bundle.artifacts:
        reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
        if reference not in declared:
            raise TaskClosureIneligible("a Run artifact is not declared by the Task")

    state: TaskState
    evaluation: TaskClosureEvaluation | None = None
    if run_state == "COMPLETED":
        review = head.review
        if review is None:
            raise TaskClosureIneligible("the user's review decision is not recorded")
        if head.evaluation_plan_sha256 is None:
            raise TaskClosureIneligible("Task has no evaluation plan pin")
        selected = _select_report(ports, task, head.evaluation_plan_sha256, review, bundle)
        if selected is None:
            raise TaskClosureIneligible("Task has no published user review report")
        if recompute:
            _recompute(ports, review, bundle)
        outcome = selected.report.outcome
        evaluation = TaskClosureEvaluation(
            report_ref=selected.reference,
            report_sha256=selected.record.content_sha256,
            plan_sha256=head.evaluation_plan_sha256,
            outcome=outcome,
        )
        state = "COMPLETED" if outcome == "PASSED" else "FAILED"
    else:
        if head.review is not None:
            raise TaskClosureIneligible("a Run that did not complete closes without a review")
        state = run_state
    evidence = TaskClosureEvidence(
        run_storage_revision=stored.storage_revision,
        run_state=run_state,
        evaluation=evaluation,
        product=attempts,
    )
    return state, evidence


def _select_report(
    ports: _Ports,
    task: TaskRecord,
    plan_pin: str,
    review: TaskReviewDecision,
    bundle: ExecutionBundle,
) -> _Selected | None:
    """Pick the last validation reference whose verified bytes are the stored review's report."""
    try:
        input_digest = product_task_input_sha256(task)
    except EvaluationValidationError as error:
        raise TaskClosureIneligible("Task inputs cannot be evaluated") from error
    records = {(item.artifact_id, item.scope): item for item in bundle.artifacts}
    for reference in reversed(task.validation_artifact_refs):
        record = records.get((reference.artifact_id, reference.scope))
        if record is None or record.byte_count > _MAX_REPORT_BYTES:
            continue
        content = read_verified_artifact(reference, ports.execution_store, ports.content_store)
        try:
            report = decode_review_report(content)
        except (TypeError, ValueError):
            continue
        if report.plan_sha256 != plan_pin or report.task_input_sha256 != input_digest:
            continue
        if _review_facts(report) != _decision_facts(review):
            raise TaskClosureInconsistentEvidence(
                "the published review report differs from the stored review decision"
            )
        return _Selected(report=report, reference=reference, record=record)
    return None


def _recompute(
    ports: _Ports,
    review: TaskReviewDecision,
    bundle: ExecutionBundle,
) -> None:
    """Verify the reviewed result bytes and that its recorded head is the decision's head."""
    reviewed = next(
        (
            item
            for item in bundle.artifacts
            if item.artifact_id == review.result_artifact.artifact_id
            and item.scope == review.result_artifact.scope
        ),
        None,
    )
    if reviewed is None or reviewed.content_sha256 != review.result_artifact_sha256:
        raise TaskClosureInconsistentEvidence("the reviewed result is not in the Run history")
    content = read_verified_artifact(
        review.result_artifact, ports.execution_store, ports.content_store
    )
    if hashlib.sha256(content).hexdigest() != review.result_artifact_sha256:
        raise TaskClosureInconsistentEvidence("the reviewed result bytes do not match the decision")
    try:
        change = decode_change_report(content)
    except (TypeError, ValueError) as error:
        raise TaskClosureInconsistentEvidence(
            "the reviewed result is not a readable change report"
        ) from error
    if change.head_commit_id != review.head_commit_id:
        raise TaskClosureInconsistentEvidence(
            "the review head commit differs from the head commit of the result"
        )


def _review_facts(report: UserReviewReport) -> tuple[object, ...]:
    return (
        report.decision,
        report.actor_id,
        report.decided_at,
        report.result_artifact,
        report.result_artifact_sha256,
        report.head_commit_id,
    )


def _decision_facts(review: TaskReviewDecision) -> tuple[object, ...]:
    return (
        review.decision,
        review.actor_id,
        review.decided_at,
        review.result_artifact,
        review.result_artifact_sha256,
        review.head_commit_id,
    )


def _verify_closing_diff(original: TaskRecord, closed: TaskRecord) -> None:
    before = original.model_dump(mode="python")
    after = closed.model_dump(mode="python")
    for data in (before, after):
        for field in ("state", "updated_at", "finished_at"):
            data.pop(field)
    if before != after:
        raise TaskClosureError("Task closure changed fields outside the closing set")
    if closed.updated_at < original.updated_at:
        raise TaskClosureError("Task closure moved updated_at backwards")


def _write_id(head: StoredTaskRecord, closed: TaskRecord, evidence: TaskClosureEvidence) -> str:
    assert head.current_run is not None
    payload = {
        "encoding": _ENCODING,
        "key": head.key.model_dump(mode="json"),
        "task": closed.model_dump(mode="json"),
        "current_run": head.current_run.model_dump(mode="json"),
        "evaluation_plan_sha256": head.evaluation_plan_sha256,
        "closure": evidence.model_dump(mode="json"),
        "review": None if head.review is None else head.review.model_dump(mode="json"),
        "reason": _REASON,
        "expected_revision": head.storage_revision,
    }
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    digest = hashlib.sha256(encoded).digest()
    return f"tp.{base64.b32encode(digest).decode('ascii').rstrip('=').lower()}"


__all__ = [
    "close_product_task",
    "close_task_for_runner_kind",
    "record_user_review",
]
