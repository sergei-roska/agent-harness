"""Portable current-Task journal contracts and lifecycle validation."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    AfterValidator,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    ValidationError,
    model_serializer,
)

from agent_harness.contracts import ArtifactReference, RunScope, TaskRecord
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import TaskState
from agent_harness.state.interfaces import StorageError

_DIGEST = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]


def _nonblank_reason(value: str) -> str:
    if not value.strip():
        raise ValueError("reason must not be blank")
    return value


ReasonText = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=1024),
    AfterValidator(_nonblank_reason),
]


class TaskKey(ContractModel):
    """Explicit Project/Task identity for current authority and receipt history."""

    project_id: OpaqueId
    task_id: OpaqueId


class TaskClosureEvaluation(ContractModel):
    """Claimed evaluation facts bound to one published, byte-verified report."""

    report_ref: ArtifactReference
    report_sha256: _DIGEST
    plan_sha256: _DIGEST
    outcome: Literal["PASSED", "FAILED"]


class TaskClosureEvidence(ContractModel):
    """Pinned immutable facts that justify a terminal Task after Run attachment."""

    run_storage_revision: int = Field(strict=True, gt=0)
    run_state: Literal["COMPLETED", "FAILED", "CANCELLED"]
    attempt_id: OpaqueId
    invocation_fingerprint: _DIGEST
    evaluation: TaskClosureEvaluation | None = None


class StoredTaskRecord(ContractModel):
    """Current Task facts at one immutable journal revision."""

    storage_revision: int = Field(strict=True, gt=0)
    task: TaskRecord
    current_run: RunScope | None = None
    evaluation_plan_sha256: _DIGEST | None = None
    closure: TaskClosureEvidence | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_closure(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.closure is None:
            data.pop("closure", None)
        return data

    @property
    def key(self) -> TaskKey:
        return TaskKey(project_id=self.task.project_id, task_id=self.task.task_id)


class TaskWriteRequest(ContractModel):
    """Compare-and-swap Task transition with a caller-sanitized reason."""

    write_id: OpaqueId
    task: TaskRecord
    current_run: RunScope | None = None
    evaluation_plan_sha256: _DIGEST | None = None
    closure: TaskClosureEvidence | None = None
    reason: ReasonText
    expected_revision: int | None = Field(default=None, strict=True, gt=0)

    @model_serializer(mode="wrap")
    def _omit_empty_closure(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.closure is None:
            data.pop("closure", None)
        return data


class TaskWriteReceipt(ContractModel):
    """Original immutable Task decision and its commit timestamp."""

    write_id: OpaqueId
    stored: StoredTaskRecord
    reason: ReasonText
    committed_at: AwareUtcTimestamp


class TaskStoreConflict(StorageError):
    """A Task identity, compare-and-swap value, or lifecycle transition conflicts."""


class TaskReferenceError(StorageError):
    """A new Task write refers to missing or mismatched stored history."""


class TaskClosurePortsMissing(StorageError):
    """A Task chain holds closure evidence but a required history port was not supplied."""


class TaskStore(Protocol):
    """Synchronous authoritative current-Task and immutable-receipt boundary."""

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None: ...

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None: ...

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt: ...


def validate_task_write_receipt(request: TaskWriteRequest, receipt: TaskWriteReceipt) -> None:
    """Raise ValueError unless a stored receipt exactly represents its request."""
    if not isinstance(request, TaskWriteRequest) or not isinstance(receipt, TaskWriteReceipt):
        raise TypeError("request and receipt must use Task journal models")
    try:
        request = TaskWriteRequest.model_validate_json(request.model_dump_json())
        receipt = TaskWriteReceipt.model_validate_json(receipt.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("Task write request or receipt is invalid") from error
    expected_revision = 1 if request.expected_revision is None else request.expected_revision + 1
    expected = StoredTaskRecord(
        storage_revision=expected_revision,
        task=request.task,
        current_run=request.current_run,
        evaluation_plan_sha256=request.evaluation_plan_sha256,
        closure=request.closure,
    )
    if receipt.write_id != request.write_id:
        raise ValueError("receipt write_id does not match the request")
    if receipt.reason != request.reason:
        raise ValueError("receipt reason does not match the request")
    if receipt.stored != expected:
        raise ValueError("receipt stored Task does not match the request")


def immutable_task_inputs(task: TaskRecord) -> tuple[object, ...]:
    """Return the fields fixed for the lifetime of a Task journal identity."""
    return (
        task.project_id,
        task.task_id,
        task.snapshot_id,
        task.created_at,
        task.goal,
        task.constraints,
        task.acceptance_criteria,
    )


def task_references(task: TaskRecord) -> tuple[ArtifactReference, ...]:
    return (*task.result_artifact_refs, *task.validation_artifact_refs)


def reference_key(reference: ArtifactReference) -> tuple[str, str, str, str]:
    return (
        reference.scope.project_id,
        reference.scope.task_id,
        reference.scope.run_id,
        reference.artifact_id,
    )


_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
RUN_STATE_ATTEMPT_OUTCOME: Mapping[str, str] = MappingProxyType(
    {
        "COMPLETED": "SUCCEEDED",
        "FAILED": "FAILED",
        "CANCELLED": "CANCELLED",
    }
)


def validate_closure_outcome(state: TaskState, closure: TaskClosureEvidence) -> None:
    """Raise TaskStoreConflict unless the Task state follows the closure outcome table."""
    evaluation = closure.evaluation
    if state == "COMPLETED":
        allowed = (
            closure.run_state == "COMPLETED"
            and evaluation is not None
            and evaluation.outcome == "PASSED"
        )
    elif state == "FAILED":
        allowed = (closure.run_state == "FAILED" and evaluation is None) or (
            closure.run_state == "COMPLETED"
            and evaluation is not None
            and evaluation.outcome == "FAILED"
        )
    elif state == "CANCELLED":
        allowed = closure.run_state == "CANCELLED" and evaluation is None
    else:
        allowed = False
    if not allowed:
        raise TaskStoreConflict("Task state does not follow from the closure evidence")


def validate_task_shape(
    task: TaskRecord,
    current_run: RunScope | None,
    *,
    initial: bool,
    closure: TaskClosureEvidence | None = None,
    evaluation_plan_sha256: str | None = None,
) -> None:
    """Validate lifecycle shape independent of supplied history ports."""
    if current_run is not None and (
        current_run.project_id != task.project_id or current_run.task_id != task.task_id
    ):
        raise TaskStoreConflict("selected Run must belong to this Project and Task")
    if task.state in _TERMINAL_STATES:
        if current_run is None:
            if task.state == "COMPLETED":
                raise TaskStoreConflict("COMPLETED requires a selected Run and closure evidence")
            if task.result_artifact_refs or task.validation_artifact_refs:
                raise TaskStoreConflict("terminal Task writes require an unattached Run-free Task")
            if closure is not None:
                raise TaskStoreConflict("closure evidence requires a selected Run")
        else:
            if closure is None:
                raise TaskStoreConflict("terminal Task writes after Run attachment need closure")
            validate_closure_outcome(task.state, closure)
            if task.finished_at != task.updated_at:
                raise TaskStoreConflict("closing Task finished_at must equal updated_at")
            if closure.evaluation is not None:
                if evaluation_plan_sha256 != closure.evaluation.plan_sha256:
                    raise TaskStoreConflict("closure plan does not match the Task evaluation pin")
                if closure.evaluation.report_ref not in task.validation_artifact_refs:
                    raise TaskStoreConflict("closure report is not a validation reference")
    else:
        if closure is not None:
            raise TaskStoreConflict("closure evidence is only valid on a terminal Task")
        if task.state == "PENDING":
            if current_run is not None:
                raise TaskStoreConflict("PENDING Tasks cannot select a Run")
            if task.result_artifact_refs or task.validation_artifact_refs:
                raise TaskStoreConflict("PENDING Tasks cannot contain artifact references")
        elif current_run is None:
            raise TaskStoreConflict("started Tasks require a selected Run")

    if initial and (
        task.state != "PENDING"
        or current_run is not None
        or task.result_artifact_refs
        or task.validation_artifact_refs
        or task.finished_at is not None
    ):
        raise TaskStoreConflict("initial Task revision must be a clean PENDING creation")


def validate_reference_categories(task: TaskRecord) -> None:
    """Require exact Project/Task lineage and per-category uniqueness."""
    for references, label in (
        (task.result_artifact_refs, "result"),
        (task.validation_artifact_refs, "validation"),
    ):
        keys = tuple(reference_key(reference) for reference in references)
        if len(keys) != len(set(keys)):
            raise TaskStoreConflict(f"Task {label} references contain duplicates")
        if any(
            reference.scope.project_id != task.project_id or reference.scope.task_id != task.task_id
            for reference in references
        ):
            raise TaskReferenceError("Task artifact reference has a different Project or Task")


def validate_reference_append(previous: TaskRecord, current: TaskRecord) -> None:
    for old_refs, new_refs, label in (
        (previous.result_artifact_refs, current.result_artifact_refs, "result"),
        (previous.validation_artifact_refs, current.validation_artifact_refs, "validation"),
    ):
        if len(new_refs) < len(old_refs) or new_refs[: len(old_refs)] != old_refs:
            raise TaskStoreConflict(f"Task cannot remove or rewrite {label} references")


_ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    "PENDING": frozenset({"RUNNING", "FAILED", "CANCELLED"}),
    "RUNNING": frozenset(
        {
            "WAITING_FOR_QUOTA",
            "WAITING_FOR_APPROVAL",
            "RECOVERING",
            "COMPLETED",
            "FAILED",
            "CANCELLED",
        }
    ),
    "WAITING_FOR_QUOTA": frozenset({"RUNNING", "RECOVERING"}),
    "WAITING_FOR_APPROVAL": frozenset({"RUNNING", "RECOVERING"}),
    "RECOVERING": frozenset(
        {"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "COMPLETED", "FAILED", "CANCELLED"}
    ),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
    "COMPLETED": frozenset(),
}


def validate_task_transition(previous: StoredTaskRecord, request: TaskWriteRequest) -> None:
    """Validate allowed current Task progression and retained immutable facts."""
    old_task = previous.task
    task = request.task
    if immutable_task_inputs(old_task) != immutable_task_inputs(task):
        raise TaskStoreConflict("Task immutable inputs cannot change")
    if previous.evaluation_plan_sha256 != request.evaluation_plan_sha256:
        raise TaskStoreConflict("Task evaluation policy pin cannot change")
    if previous.current_run is not None:
        if request.current_run != previous.current_run:
            raise TaskStoreConflict("selected Task Run cannot change")
    elif old_task.state != "PENDING":
        raise TaskStoreConflict("non-PENDING Task requires its selected Run")

    allowed = _ALLOWED_TRANSITIONS[old_task.state]
    same_state_append = task.state == old_task.state and task.state not in {
        "PENDING",
        "FAILED",
        "CANCELLED",
        "COMPLETED",
    }
    if task.state == old_task.state and not same_state_append:
        raise TaskStoreConflict("same-state Task write is unsupported")
    if task.state != old_task.state and task.state not in allowed:
        raise TaskStoreConflict("Task lifecycle transition is unsupported")
    if old_task.state in {"FAILED", "CANCELLED", "COMPLETED"}:
        raise TaskStoreConflict("terminal Task state is immutable")
    if task.updated_at < old_task.updated_at:
        raise TaskStoreConflict("Task updated_at cannot move backward")
    if task.finished_at is not None and task.finished_at < old_task.updated_at:
        raise TaskStoreConflict("terminal Task finish cannot precede its previous update")
    validate_reference_categories(task)
    validate_reference_append(old_task, task)
    references_added = (
        task.result_artifact_refs != old_task.result_artifact_refs
        or task.validation_artifact_refs != old_task.validation_artifact_refs
    )
    if same_state_append and not references_added:
        raise TaskStoreConflict("same-state Task writes must append artifact references")
    if task.state in _TERMINAL_STATES and old_task.state != "PENDING" and references_added:
        raise TaskStoreConflict("a closing Task write cannot change artifact references")
    if (
        task.state in {"FAILED", "CANCELLED"}
        and old_task.state == "PENDING"
        and (
            request.current_run is not None
            or task.result_artifact_refs
            or task.validation_artifact_refs
        )
    ):
        raise TaskStoreConflict("pre-start terminal Task writes cannot hold a Run or references")


__all__ = [
    "RUN_STATE_ATTEMPT_OUTCOME",
    "StoredTaskRecord",
    "TaskClosureEvaluation",
    "TaskClosureEvidence",
    "TaskClosurePortsMissing",
    "TaskKey",
    "TaskReferenceError",
    "TaskStore",
    "TaskStoreConflict",
    "TaskWriteReceipt",
    "TaskWriteRequest",
    "immutable_task_inputs",
    "reference_key",
    "task_references",
    "validate_closure_outcome",
    "validate_reference_append",
    "validate_reference_categories",
    "validate_task_shape",
    "validate_task_transition",
    "validate_task_write_receipt",
]
