"""Recoverable artifact and evaluation-report publication across three local stores."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import Field, ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.evaluation import (
    EvaluationValidationError,
    TaskEvaluationReport,
    UserReviewReport,
    decode_evaluation_report,
    encode_evaluation_report,
    encode_review_report,
    product_task_input_sha256,
    task_evaluation_input_sha256,
)
from agent_harness.core.evaluation import evaluate_fixture_task
from agent_harness.state import (
    ArtifactContentStore,
    ExecutionStore,
    ExecutionStoreConflict,
    ExecutionWriteRequest,
    StorageCorruptionError,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
    TaskStoreConflict,
    TaskWriteRequest,
    artifact_locator,
    read_verified_artifact,
    validate_execution_write_receipt,
    validate_task_write_receipt,
)
from agent_harness.state.invocations import ProviderInvocationHistory, ProviderInvocationRecord

PublicationCategory = Literal["RESULT", "VALIDATION"]

_MAX_CONTENT_BYTES = 16_777_216
_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_PUBLISHABLE_TASK_STATES = frozenset(
    {"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"}
)
_REPORT_TASK_STATES = frozenset({"RUNNING", "RECOVERING"})
_REASONS: dict[str, str] = {
    "RESULT": "Result artifact reference published.",
    "VALIDATION": "Validation artifact reference published.",
}
_REPORT_MEDIA_TYPE = "application/json"

Clock = Callable[[], datetime]


class ArtifactPublicationError(Exception):
    """Base class for portable artifact publication failures."""


class ArtifactPublicationIneligible(ArtifactPublicationError):
    """The request or current stored state does not permit publication."""


class ArtifactPublicationConflict(ArtifactPublicationError):
    """Existing history conflicts with the request or a compare-and-swap was lost."""


class ArtifactPublication(ContractModel):
    """Verified observation of one published artifact and its Task reference."""

    reference: ArtifactReference
    category: PublicationCategory
    record: ArtifactRecord
    run_storage_revision: int = Field(strict=True, gt=0)
    task_storage_revision: int = Field(strict=True, gt=0)


@dataclass(frozen=True)
class _Ports:
    task_store: TaskStore
    execution_store: ExecutionStore
    content_store: ArtifactContentStore
    invocation_history: ProviderInvocationHistory


def publish_result_artifact(
    record: ArtifactRecord,
    content: bytes,
    *,
    task_key: TaskKey,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
    invocation_history: ProviderInvocationHistory,
    clock: Clock | None = None,
) -> ArtifactPublication:
    """Publish bytes as a RESULT artifact of the Task's selected Run, recoverably."""
    return _publish(
        record,
        content,
        "RESULT",
        task_key,
        _Ports(task_store, execution_store, content_store, invocation_history),
        clock,
        None,
    )


def publish_validation_artifact(
    record: ArtifactRecord,
    content: bytes,
    *,
    task_key: TaskKey,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
    invocation_history: ProviderInvocationHistory,
    clock: Clock | None = None,
) -> ArtifactPublication:
    """Publish bytes as a VALIDATION artifact of the Task's selected Run, recoverably.

    Only canonical Harness-owned workflow documents use this (the Reviewer/Tester workflow); the
    caller owns the content rules. A repeat after a crash finishes whichever store write is
    missing and an artifact already present with other metadata is a conflict.
    """
    return _publish(
        record,
        content,
        "VALIDATION",
        task_key,
        _Ports(task_store, execution_store, content_store, invocation_history),
        clock,
        None,
    )


def publish_evaluation_report(
    report: TaskEvaluationReport,
    *,
    artifact_id: str,
    created_at: datetime,
    task_key: TaskKey,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
    invocation_history: ProviderInvocationHistory,
    fixture_test_only: bool = False,
    clock: Clock | None = None,
) -> ArtifactPublication:
    """Publish a recomputed fixture evaluation report as the Task's VALIDATION artifact."""
    if fixture_test_only is not True:
        raise EvaluationValidationError("report publication requires explicit test-only opt-in")
    content = encode_evaluation_report(report)
    valid_key = _validate_key(task_key)
    ports = _Ports(task_store, execution_store, content_store, invocation_history)
    head = _load_task(ports, valid_key)
    if head is None or head.current_run is None:
        raise ArtifactPublicationIneligible("Task has no selected Run")
    digest = hashlib.sha256(content).hexdigest()
    record = ArtifactRecord.model_validate(
        {
            "artifact_id": artifact_id,
            "scope": head.current_run.model_dump(mode="python"),
            "locator": artifact_locator(digest),
            "content_sha256": digest,
            "byte_count": len(content),
            "media_type": _REPORT_MEDIA_TYPE,
            "created_at": created_at,
        }
    )

    def check(task_head: StoredTaskRecord) -> None:
        _check_report(task_head, report, record, ports)

    return _publish(record, content, "VALIDATION", valid_key, ports, clock, check)


def publish_review_report(
    report: UserReviewReport,
    *,
    artifact_id: str,
    created_at: datetime,
    task_key: TaskKey,
    task_store: TaskStore,
    execution_store: ExecutionStore,
    content_store: ArtifactContentStore,
    invocation_history: ProviderInvocationHistory,
    clock: Clock | None = None,
) -> ArtifactPublication:
    """Publish the user's review report as the PRODUCT Task's VALIDATION artifact, recoverably.

    The report must repeat the stored review decision of the Task exactly and be pinned to the
    Task inputs and evaluation plan; the Task must be open (RUNNING or RECOVERING) so that the
    decision can then be closed.
    """
    content = encode_review_report(report)
    valid_key = _validate_key(task_key)
    ports = _Ports(task_store, execution_store, content_store, invocation_history)
    head = _load_task(ports, valid_key)
    if head is None or head.current_run is None:
        raise ArtifactPublicationIneligible("Task has no selected Run")
    digest = hashlib.sha256(content).hexdigest()
    record = ArtifactRecord.model_validate(
        {
            "artifact_id": artifact_id,
            "scope": head.current_run.model_dump(mode="python"),
            "locator": artifact_locator(digest),
            "content_sha256": digest,
            "byte_count": len(content),
            "media_type": _REPORT_MEDIA_TYPE,
            "created_at": created_at,
        }
    )

    def check(task_head: StoredTaskRecord) -> None:
        _check_review_report(task_head, report, record)

    return _publish(record, content, "VALIDATION", valid_key, ports, clock, check)


def _publish(
    record: ArtifactRecord,
    content: bytes,
    category: PublicationCategory,
    task_key: TaskKey,
    ports: _Ports,
    clock: Clock | None,
    report_check: Callable[[StoredTaskRecord], None] | None,
) -> ArtifactPublication:
    valid_record = _validate_input(record, content)
    valid_key = _validate_key(task_key)
    reference = ArtifactReference(artifact_id=valid_record.artifact_id, scope=valid_record.scope)

    head = _load_task(ports, valid_key)
    if head is None:
        raise ArtifactPublicationIneligible("Task does not exist")
    if head.current_run != valid_record.scope:
        raise ArtifactPublicationIneligible("artifact scope is not the Task's selected Run")
    _reject_other_category(head.task, reference, category)
    if _declares(head.task, reference, category):
        return _observe(valid_record, reference, category, valid_key, ports)

    # Full eligibility before the first write; nothing below this line has written yet.
    now = _utc_now(clock)
    if valid_record.created_at > now:
        raise ArtifactPublicationIneligible("artifact created_at is later than the current clock")
    _check_task_state(head, category)
    stored_bundle = _load_bundle(ports, valid_record.scope)
    _check_run(stored_bundle, valid_record, ports)
    if report_check is not None:
        report_check(head)
    _plan_run_write(stored_bundle, valid_record)
    _plan_task_write(head, valid_record, reference, category)

    # Step 1: bytes and complete metadata.
    ports.content_store.save_artifact(valid_record, content)

    # Step 2: Run history, re-checked on the exact head that becomes the CAS base.
    stored_bundle = _load_bundle(ports, valid_record.scope)
    _check_run(stored_bundle, valid_record, ports)
    run_request = _plan_run_write(stored_bundle, valid_record)
    if run_request is not None:
        try:
            run_receipt = ports.execution_store.write_run_bundle(run_request)
        except ExecutionStoreConflict as error:
            raise ArtifactPublicationConflict("Run history write was rejected") from error
        validate_execution_write_receipt(run_request, run_receipt)

    # Step 3: Task reference, re-checked on the exact head that becomes the CAS base.
    head = _load_task(ports, valid_key)
    if head is None:
        raise ArtifactPublicationIneligible("Task does not exist")
    if head.current_run != valid_record.scope:
        raise ArtifactPublicationIneligible("artifact scope is not the Task's selected Run")
    _reject_other_category(head.task, reference, category)
    if not _declares(head.task, reference, category):
        _check_task_state(head, category)
        if report_check is not None:
            report_check(head)
        task_request = _plan_task_write(head, valid_record, reference, category)
        try:
            task_receipt = ports.task_store.write_task(task_request)
        except TaskStoreConflict as error:
            raise ArtifactPublicationConflict("Task reference write was rejected") from error
        validate_task_write_receipt(task_request, task_receipt)

    # Step 4: verified observation.
    return _observe(valid_record, reference, category, valid_key, ports)


def _validate_input(record: ArtifactRecord, content: bytes) -> ArtifactRecord:
    if not isinstance(record, ArtifactRecord):
        raise TypeError("record must be an ArtifactRecord")
    if type(content) is not bytes:
        raise TypeError("content must be bytes")
    try:
        valid = ArtifactRecord.model_validate_json(record.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("record is not a valid ArtifactRecord") from error
    if len(content) > _MAX_CONTENT_BYTES:
        raise ValueError("content exceeds the storage format ceiling")
    if len(content) != valid.byte_count:
        raise ValueError("content length does not match artifact metadata")
    digest = hashlib.sha256(content).hexdigest()
    if digest != valid.content_sha256:
        raise ValueError("content digest does not match artifact metadata")
    if valid.locator != artifact_locator(digest):
        raise ValueError("artifact locator does not match the content digest")
    return valid


def _validate_key(task_key: TaskKey) -> TaskKey:
    if not isinstance(task_key, TaskKey):
        raise TypeError("task_key must be a TaskKey")
    try:
        return TaskKey.model_validate_json(task_key.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("task_key is not a valid TaskKey") from error


def _utc_now(clock: Clock | None) -> datetime:
    if clock is None:
        return datetime.now(UTC)
    value = clock()
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock must return an aware datetime")
    return value


def _load_task(ports: _Ports, key: TaskKey) -> StoredTaskRecord | None:
    head = ports.task_store.get_task(key)
    if head is None:
        return None
    if not isinstance(head, StoredTaskRecord) or head.key != key:
        raise StorageCorruptionError("Task store returned a mismatched Task head")
    return head


def _load_bundle(ports: _Ports, scope: RunScope) -> StoredExecutionBundle:
    stored = ports.execution_store.get_run_bundle(scope)
    if stored is None:
        raise ArtifactPublicationIneligible("selected Run has no execution bundle")
    if not isinstance(stored, StoredExecutionBundle) or stored.scope != scope:
        raise StorageCorruptionError("execution store returned a mismatched Run bundle")
    return stored


def _references(task: TaskRecord, category: str) -> tuple[ArtifactReference, ...]:
    if category == "RESULT":
        return task.result_artifact_refs
    return task.validation_artifact_refs


def _declares(task: TaskRecord, reference: ArtifactReference, category: str) -> bool:
    return reference in _references(task, category)


def _reject_other_category(task: TaskRecord, reference: ArtifactReference, category: str) -> None:
    other = "VALIDATION" if category == "RESULT" else "RESULT"
    if _declares(task, reference, other):
        raise ArtifactPublicationConflict("artifact is already declared in the other category")


def _check_task_state(head: StoredTaskRecord, category: str) -> None:
    state = head.task.state
    if state not in _PUBLISHABLE_TASK_STATES:
        raise ArtifactPublicationIneligible("Task state does not permit publication")
    if category == "VALIDATION" and state not in _REPORT_TASK_STATES:
        raise ArtifactPublicationIneligible("Task state does not permit report publication")


def _check_run(stored: StoredExecutionBundle, record: ArtifactRecord, ports: _Ports) -> None:
    bundle = stored.bundle
    run = bundle.run
    if run.state in _TERMINAL_STATES:
        raise ArtifactPublicationIneligible("terminal Runs are closed to publication")
    if record.created_at < run.created_at:
        raise ArtifactPublicationIneligible("artifact created_at precedes the Run")
    for existing in bundle.artifacts:
        if existing.artifact_id == record.artifact_id and existing != record:
            raise ArtifactPublicationConflict("Run history holds a different artifact record")
    if bundle.task.runner_kind == "PRODUCT":
        _check_product_attempts(bundle, ports)
        return
    # Settled execution: the offline bridge fences the Run head it pinned, so a Run write
    # while an invocation is unsettled would leave the bridge permanently inconsistent.
    if not bundle.attempts:
        if run.checkpoint_ref is not None:
            raise ArtifactPublicationIneligible("Run without Attempts has a checkpoint reference")
        return
    if run.checkpoint_ref is None:
        raise ArtifactPublicationIneligible("Run has no projected checkpoint")
    for attempt in bundle.attempts:
        invocation = ports.invocation_history.get_invocation_for_attempt(
            run.scope, attempt.attempt_id
        )
        if invocation is None:
            raise ArtifactPublicationIneligible("an Attempt has no retained invocation")
        if (
            not isinstance(invocation, ProviderInvocationRecord)
            or invocation.plan.request.scope != run.scope
            or invocation.plan.request.attempt_id != attempt.attempt_id
        ):
            raise StorageCorruptionError("invocation history returned a mismatched record")
        if invocation.phase != "RECEIVED":
            raise ArtifactPublicationIneligible("an Attempt invocation is not settled")


def _check_product_attempts(bundle: ExecutionBundle, ports: _Ports) -> None:
    """A PRODUCT Run has no offline checkpoint; each Attempt is received or reconciled.

    A reconciled crash Attempt carries a recorded reconciliation decision instead of a receipt,
    so it no longer blocks publication (M2-03d3a, carry-over of the d2 review).
    """
    run = bundle.run
    for attempt in bundle.attempts:
        invocation = ports.invocation_history.get_invocation_for_attempt(
            run.scope, attempt.attempt_id
        )
        if invocation is None:
            raise ArtifactPublicationIneligible("an Attempt has no retained invocation")
        if (
            not isinstance(invocation, ProviderInvocationRecord)
            or invocation.plan.request.scope != run.scope
            or invocation.plan.request.attempt_id != attempt.attempt_id
        ):
            raise StorageCorruptionError("invocation history returned a mismatched record")
        if attempt.reconciliation is not None:
            if invocation.phase == "PLANNED":
                raise ArtifactPublicationIneligible("a reconciled Attempt was never dispatched")
            continue
        if invocation.phase != "RECEIVED":
            raise ArtifactPublicationIneligible("an Attempt invocation is not settled")


def _check_review_report(
    head: StoredTaskRecord, report: UserReviewReport, record: ArtifactRecord
) -> None:
    task = head.task
    if task.runner_kind != "PRODUCT":
        raise ArtifactPublicationIneligible("a review report belongs to a PRODUCT Task")
    if task.state not in _REPORT_TASK_STATES:
        raise ArtifactPublicationIneligible("Task state does not permit report publication")
    review = head.review
    if review is None:
        raise ArtifactPublicationIneligible("the review decision is not stored on the Task")
    if (report.project_id, report.task_id, report.snapshot_id) != (
        task.project_id,
        task.task_id,
        task.snapshot_id,
    ):
        raise ArtifactPublicationIneligible("report identity does not match the Task")
    try:
        input_digest = product_task_input_sha256(task)
    except EvaluationValidationError as error:
        raise ArtifactPublicationIneligible("Task inputs cannot be evaluated") from error
    if report.task_input_sha256 != input_digest:
        raise ArtifactPublicationIneligible("report is pinned to different Task inputs")
    if head.evaluation_plan_sha256 is None or head.evaluation_plan_sha256 != report.plan_sha256:
        raise ArtifactPublicationIneligible("report plan does not match the Task evaluation pin")
    if (
        report.decision,
        report.actor_id,
        report.decided_at,
        report.result_artifact,
        report.result_artifact_sha256,
        report.head_commit_id,
    ) != (
        review.decision,
        review.actor_id,
        review.decided_at,
        review.result_artifact,
        review.result_artifact_sha256,
        review.head_commit_id,
    ):
        raise ArtifactPublicationIneligible("report differs from the stored review decision")
    if record.created_at < report.decided_at:
        raise ArtifactPublicationIneligible("artifact created_at precedes the review decision")


def _check_report(
    head: StoredTaskRecord, report: TaskEvaluationReport, record: ArtifactRecord, ports: _Ports
) -> None:
    task = head.task
    if task.state not in _REPORT_TASK_STATES:
        raise ArtifactPublicationIneligible("Task state does not permit report publication")
    if (report.project_id, report.task_id, report.snapshot_id) != (
        task.project_id,
        task.task_id,
        task.snapshot_id,
    ):
        raise ArtifactPublicationIneligible("report identity does not match the Task")
    try:
        input_digest = task_evaluation_input_sha256(task)
    except EvaluationValidationError as error:
        raise ArtifactPublicationIneligible("Task inputs cannot be evaluated") from error
    if report.task_input_sha256 != input_digest:
        raise ArtifactPublicationIneligible("report is pinned to different Task inputs")
    if head.evaluation_plan_sha256 is None or head.evaluation_plan_sha256 != report.plan_sha256:
        raise ArtifactPublicationIneligible("report plan does not match the Task evaluation pin")
    if record.created_at < report.evaluated_at:
        raise ArtifactPublicationIneligible("artifact created_at precedes the evaluation time")
    try:
        recomputed = evaluate_fixture_task(
            task,
            report.plan,
            ports.execution_store,
            ports.content_store,
            evaluated_at=report.evaluated_at,
            fixture_test_only=True,
        )
    except EvaluationValidationError as error:
        raise ArtifactPublicationIneligible("report cannot be recomputed from the Task") from error
    if recomputed != report:
        raise ArtifactPublicationIneligible("report does not match its recomputed evaluation")


def _plan_run_write(
    stored: StoredExecutionBundle, record: ArtifactRecord
) -> ExecutionWriteRequest | None:
    """Build the artifact-only Run bundle write, or None if the record is already present."""
    bundle = stored.bundle
    if any(existing == record for existing in bundle.artifacts):
        return None
    run_updated = max(bundle.run.updated_at, record.created_at)
    data = bundle.model_dump(mode="python")
    data["run"]["updated_at"] = run_updated
    data["task"]["updated_at"] = max(bundle.task.updated_at, run_updated)
    data["artifacts"] = [*data["artifacts"], record.model_dump(mode="python")]
    updated = ExecutionBundle.model_validate(data)
    _verify_artifact_only_projection(bundle, updated, record)
    return ExecutionWriteRequest(
        write_id=_write_id(
            "pa",
            "agent-harness-artifact-publication-run-v1",
            {
                "scope": bundle.run.scope.model_dump(mode="json"),
                "expected_revision": stored.storage_revision,
                "bundle": updated.model_dump(mode="json"),
            },
        ),
        bundle=updated,
        expected_revision=stored.storage_revision,
    )


def _verify_artifact_only_projection(
    original: ExecutionBundle, updated: ExecutionBundle, record: ArtifactRecord
) -> None:
    before = original.model_dump(mode="python")
    after = updated.model_dump(mode="python")
    for data in (before, after):
        data["run"].pop("updated_at")
        data["task"].pop("updated_at")
    after_artifacts = after.pop("artifacts")
    before_artifacts = before.pop("artifacts")
    if (
        before != after
        or tuple(after_artifacts) != (*before_artifacts, record.model_dump(mode="python"))
        or updated.run.updated_at < original.run.updated_at
    ):
        raise ArtifactPublicationConflict("Run projection changed fields outside artifacts")


def _plan_task_write(
    head: StoredTaskRecord,
    record: ArtifactRecord,
    reference: ArtifactReference,
    category: str,
) -> TaskWriteRequest:
    """Build the same-state Task write that appends one reference to one category."""
    task = head.task
    field = "result_artifact_refs" if category == "RESULT" else "validation_artifact_refs"
    data = task.model_dump(mode="python")
    data[field] = [*data[field], reference.model_dump(mode="python")]
    data["updated_at"] = max(task.updated_at, record.created_at)
    updated = TaskRecord.model_validate(data)
    before = task.model_dump(mode="python")
    after = updated.model_dump(mode="python")
    for item in (before, after):
        item.pop("updated_at")
        item.pop(field)
    if before != after or updated.state != task.state:
        raise ArtifactPublicationConflict("Task update changed fields outside the reference list")
    reason = _REASONS[category]
    identity: dict[str, Any] = {
        "key": head.key.model_dump(mode="json"),
        "task": updated.model_dump(mode="json"),
        "current_run": (
            None if head.current_run is None else head.current_run.model_dump(mode="json")
        ),
        "evaluation_plan_sha256": head.evaluation_plan_sha256,
        "reason": reason,
        "expected_revision": head.storage_revision,
    }
    if head.review is not None:
        # Carried through, never dropped; the key exists only then, so earlier write IDs hold.
        identity["review"] = head.review.model_dump(mode="json")
    return TaskWriteRequest(
        write_id=_write_id("pt", "agent-harness-artifact-publication-task-v1", identity),
        task=updated,
        current_run=head.current_run,
        evaluation_plan_sha256=head.evaluation_plan_sha256,
        reason=reason,
        expected_revision=head.storage_revision,
        review=head.review,
    )


def _observe(
    record: ArtifactRecord,
    reference: ArtifactReference,
    category: PublicationCategory,
    key: TaskKey,
    ports: _Ports,
) -> ArtifactPublication:
    stored = _load_bundle(ports, record.scope)
    found = [item for item in stored.bundle.artifacts if item.artifact_id == record.artifact_id]
    if not found:
        raise StorageCorruptionError("declared artifact is missing from Run history")
    if found[0] != record:
        raise ArtifactPublicationConflict("Run history holds a different artifact record")
    read_verified_artifact(reference, ports.execution_store, ports.content_store)
    head = _load_task(ports, key)
    if head is None or not _declares(head.task, reference, category):
        raise ArtifactPublicationConflict("Task does not declare the published reference")
    return ArtifactPublication(
        reference=reference,
        category=category,
        record=record,
        run_storage_revision=stored.storage_revision,
        task_storage_revision=head.storage_revision,
    )


def _write_id(prefix: str, encoding: str, payload: dict[str, Any]) -> str:
    digest = hashlib.sha256(
        _canonical_json({"encoding": encoding, **payload}).encode("ascii")
    ).digest()
    return f"{prefix}.{base64.b32encode(digest).decode('ascii').rstrip('=').lower()}"


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    )


__all__ = [
    "ArtifactPublication",
    "ArtifactPublicationConflict",
    "ArtifactPublicationError",
    "ArtifactPublicationIneligible",
    "decode_evaluation_report",
    "encode_evaluation_report",
    "publish_evaluation_report",
    "publish_result_artifact",
    "publish_review_report",
    "publish_validation_artifact",
]
