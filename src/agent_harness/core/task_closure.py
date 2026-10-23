"""Fixture-gated Task closure from settled immutable facts, through the journal's closure rules."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.evaluation import (
    EvaluationValidationError,
    TaskEvaluationReport,
    decode_evaluation_report,
    task_evaluation_input_sha256,
)
from agent_harness.contracts.execution import TaskState
from agent_harness.core.evaluation import evaluate_fixture_task
from agent_harness.core.run_projection import is_terminal_projection_fixed_point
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

ClosureStatus = Literal["CLOSED", "ALREADY_CLOSED"]
ClosedTaskState = Literal["COMPLETED", "FAILED", "CANCELLED"]

_MAX_REPORT_BYTES = 1_048_576
_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_CLOSABLE_TASK_STATES = frozenset({"RUNNING", "RECOVERING"})
_REASON = "Task closed from verified terminal Run evidence."
_ENCODING = "agent-harness-task-closure-v1"


class TaskClosureError(Exception):
    """Base class for portable Task closure failures."""


class TaskClosureIneligible(TaskClosureError):
    """The current stored state does not permit closure; nothing was written."""


class TaskClosureInconsistentEvidence(TaskClosureError):
    """Retained evidence contradicts a published report or itself; nothing was written."""


class TaskClosureConflict(TaskClosureError):
    """A compare-and-swap was lost or the journal rejected the write; the cause is chained."""


class TaskClosure(ContractModel):
    """Observation of one terminal Task, not an authenticated acceptance decision."""

    key: TaskKey
    status: ClosureStatus
    task_state: ClosedTaskState
    task_storage_revision: int = Field(strict=True, gt=0)
    evidence: TaskClosureEvidence


@dataclass(frozen=True)
class _Ports:
    task_store: TaskStore
    execution_store: ExecutionStore
    invocation_history: ProviderInvocationHistory
    content_store: ArtifactContentStore


@dataclass(frozen=True)
class _RunFacts:
    stored: StoredExecutionBundle
    attempt: AttemptRecord
    invocation: ProviderInvocationRecord

    @property
    def fingerprint(self) -> str:
        assert self.invocation.receipt is not None
        return self.invocation.receipt.fingerprint


@dataclass(frozen=True)
class _Selected:
    report: TaskEvaluationReport
    reference: ArtifactReference
    record: ArtifactRecord


@dataclass(frozen=True)
class _Plan:
    request: TaskWriteRequest
    evidence: TaskClosureEvidence


def close_task(
    task_key: TaskKey,
    *,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    content_store: ArtifactContentStore,
    fixture_test_only: bool = False,
) -> TaskClosure:
    """Close a Task whose one-Attempt Run is terminal, once, from verified immutable facts."""
    if fixture_test_only is not True:
        raise EvaluationValidationError("Task closure requires explicit test-only opt-in")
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


def _validate_key(task_key: TaskKey) -> TaskKey:
    if not isinstance(task_key, TaskKey):
        raise TypeError("task_key must be a TaskKey")
    try:
        return TaskKey.model_validate_json(task_key.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("task_key is not a valid TaskKey") from error


def _assess(ports: _Ports, key: TaskKey) -> _Plan | TaskClosure:
    head = _load_task(ports, key)
    if head.task.state in _TERMINAL_STATES:
        return _observe_closed(ports, key, head)

    # Rule 2: an open Task with an attached Run.
    if head.task.state not in _CLOSABLE_TASK_STATES:
        raise TaskClosureIneligible("Task state does not permit closure")
    if head.current_run is None:
        raise TaskClosureIneligible("Task has no selected Run")

    # Rule 3: a terminal Run that is the projection fixed point of its retained receipt.
    facts = _load_run_facts(ports, head.current_run)
    _require_settled_run(facts)

    # Rules 4-6: declared artifacts, then the evaluation (Run COMPLETED) or its absence.
    state, evidence = _derive(ports, head.task, head.evaluation_plan_sha256, facts, recompute=True)
    run = facts.stored.bundle.run

    # Rule 7: the terminal Task, changing only state, timestamps and closure.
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
    )
    return _Plan(request=request, evidence=evidence)


def _observe_closed(ports: _Ports, key: TaskKey, head: StoredTaskRecord) -> TaskClosure:
    """Rule 1: a terminal head is the fixed point only if current facts derive its closure."""
    closure = head.closure
    if closure is None or head.current_run is None:
        raise TaskClosureIneligible("Task is terminal without closure evidence")
    facts = _load_run_facts(ports, head.current_run)
    if facts.stored.storage_revision != closure.run_storage_revision:
        raise TaskClosureIneligible("Run head is not the revision pinned by the closure")
    _require_settled_run(facts)
    previous = ports.task_store.get_task_revision(key, head.storage_revision - 1)
    if previous is None:
        raise TaskClosureIneligible("the Task revision before the closing one is missing")
    before = previous.stored
    if before.task.state not in _CLOSABLE_TASK_STATES or before.current_run != head.current_run:
        raise TaskClosureIneligible("the Task revision before the closing one is not open")
    # Never the evaluator: it rejects terminal Tasks, and the report is already published.
    state, derived = _derive(
        ports, before.task, before.evaluation_plan_sha256, facts, recompute=False
    )
    if derived != closure or state != head.task.state:
        raise TaskClosureIneligible("terminal Task does not match the current closure facts")
    return TaskClosure(
        key=key,
        status="ALREADY_CLOSED",
        task_state=state,  # type: ignore[arg-type]
        task_storage_revision=head.storage_revision,
        evidence=closure,
    )


def _load_task(ports: _Ports, key: TaskKey) -> StoredTaskRecord:
    head = ports.task_store.get_task(key)
    if head is None:
        raise TaskClosureIneligible("Task does not exist")
    if not isinstance(head, StoredTaskRecord) or head.key != key:
        raise StorageCorruptionError("Task store returned a mismatched Task head")
    return head


def _load_run_facts(ports: _Ports, scope: RunScope) -> _RunFacts:
    stored = ports.execution_store.get_run_bundle(scope)
    if stored is None:
        raise TaskClosureIneligible("selected Run has no execution bundle")
    if not isinstance(stored, StoredExecutionBundle) or stored.scope != scope:
        raise StorageCorruptionError("execution store returned a mismatched Run bundle")
    bundle = stored.bundle
    if len(bundle.steps) != 1 or len(bundle.attempts) != 1:
        raise TaskClosureIneligible("closure supports exactly one Step and one Attempt")
    attempt = bundle.attempts[0]
    if attempt.step_id != bundle.steps[0].step_id:
        raise TaskClosureIneligible("the Attempt does not belong to the only Step")
    invocation = ports.invocation_history.get_invocation_for_attempt(scope, attempt.attempt_id)
    if invocation is None:
        raise TaskClosureIneligible("the Attempt has no retained invocation")
    if (
        not isinstance(invocation, ProviderInvocationRecord)
        or invocation.plan.request.scope != scope
        or invocation.plan.request.attempt_id != attempt.attempt_id
    ):
        raise StorageCorruptionError("invocation history returned a mismatched record")
    return _RunFacts(stored=stored, attempt=attempt, invocation=invocation)


def _require_settled_run(facts: _RunFacts) -> None:
    bundle = facts.stored.bundle
    if bundle.run.state not in _TERMINAL_STATES:
        raise TaskClosureIneligible("Run is not terminal; project it first")
    if not is_terminal_projection_fixed_point(bundle, facts.invocation):
        raise TaskClosureIneligible("terminal Run is not the projection of its retained receipt")


def _derive(
    ports: _Ports,
    task: TaskRecord,
    plan_pin: str | None,
    facts: _RunFacts,
    *,
    recompute: bool,
) -> tuple[TaskState, TaskClosureEvidence]:
    """Derive the Task state and closure evidence from the Task, the Run head and the receipt."""
    bundle = facts.stored.bundle
    run_state = bundle.run.state
    if run_state != "COMPLETED" and run_state != "FAILED" and run_state != "CANCELLED":
        raise TaskClosureIneligible("Run is not terminal; project it first")

    # Rule 4: every Run artifact is declared by the Task.
    declared = (*task.result_artifact_refs, *task.validation_artifact_refs)
    for artifact in bundle.artifacts:
        reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
        if reference not in declared:
            raise TaskClosureIneligible("a Run artifact is not declared by the Task")

    state: TaskState
    evaluation: TaskClosureEvaluation | None = None
    if run_state == "COMPLETED":
        # Rule 5: the Task needs a pinned plan and a fresh published report.
        if plan_pin is None:
            raise TaskClosureIneligible("Task has no evaluation plan pin")
        selected = _select_report(ports, task, plan_pin, bundle)
        if selected is None:
            raise TaskClosureIneligible("Task has no fresh published evaluation report")
        if recompute:
            _recompute(ports, task, selected)
        outcome = selected.report.outcome
        evaluation = TaskClosureEvaluation(
            report_ref=selected.reference,
            report_sha256=selected.record.content_sha256,
            plan_sha256=plan_pin,
            outcome=outcome,
        )
        state = "COMPLETED" if outcome == "PASSED" else "FAILED"
    else:
        # Rule 6: failed and cancelled Runs close without evaluation.
        state = run_state
    evidence = TaskClosureEvidence(
        run_storage_revision=facts.stored.storage_revision,
        run_state=run_state,
        attempt_id=facts.attempt.attempt_id,
        invocation_fingerprint=facts.fingerprint,
        evaluation=evaluation,
    )
    return state, evidence


def _select_report(
    ports: _Ports, task: TaskRecord, plan_pin: str, bundle: ExecutionBundle
) -> _Selected | None:
    """Pick the last validation reference whose verified bytes are a fresh report."""
    try:
        input_digest = task_evaluation_input_sha256(task)
    except EvaluationValidationError as error:
        raise TaskClosureIneligible("Task inputs cannot be evaluated") from error
    records = {(item.artifact_id, item.scope): item for item in bundle.artifacts}
    for reference in reversed(task.validation_artifact_refs):
        record = records.get((reference.artifact_id, reference.scope))
        if record is None or record.byte_count > _MAX_REPORT_BYTES:
            continue
        content = read_verified_artifact(reference, ports.execution_store, ports.content_store)
        try:
            report = decode_evaluation_report(content)
        except (TypeError, ValueError):
            continue
        if report.plan_sha256 == plan_pin and report.task_input_sha256 == input_digest:
            return _Selected(report=report, reference=reference, record=record)
    return None


def _recompute(ports: _Ports, task: TaskRecord, selected: _Selected) -> None:
    report = selected.report
    try:
        recomputed = evaluate_fixture_task(
            task,
            report.plan,
            ports.execution_store,
            ports.content_store,
            evaluated_at=max(report.evaluated_at, task.updated_at),
            fixture_test_only=True,
        )
    except EvaluationValidationError as error:
        raise TaskClosureInconsistentEvidence(
            "published report cannot be recomputed from the Task"
        ) from error
    if _without_time(recomputed) != _without_time(report):
        raise TaskClosureInconsistentEvidence("published report does not match its recomputation")


def _without_time(report: TaskEvaluationReport) -> dict[str, object]:
    data = report.model_dump(mode="json")
    data.pop("evaluated_at")
    return data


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
        "reason": _REASON,
        "expected_revision": head.storage_revision,
    }
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    digest = hashlib.sha256(encoded).digest()
    return f"tc.{base64.b32encode(digest).decode('ascii').rstrip('=').lower()}"


__all__ = [
    "TaskClosure",
    "TaskClosureConflict",
    "TaskClosureError",
    "TaskClosureInconsistentEvidence",
    "TaskClosureIneligible",
    "close_task",
]
