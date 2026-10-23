"""Deterministic offline evaluation of pinned artifact bytes for fixture Tasks."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError, field_validator, model_validator

from agent_harness.contracts import ArtifactRecord, ArtifactReference, TaskRecord
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.state.artifacts import (
    ArtifactContentStore,
    artifact_locator,
    read_verified_artifact,
)
from agent_harness.state.execution import ArtifactHistoryError, ExecutionHistory

_MAX_CHECKS = 64
_MAX_CONTENT_BYTES = 16_777_216
_DIGEST = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
_EVALUATOR_ID: Literal["fixture-artifact-evaluator"] = "fixture-artifact-evaluator"
_EVALUATOR_VERSION: Literal[1] = 1


class EvaluationValidationError(ValueError):
    """A Task or fixture evaluation plan cannot be evaluated as declared."""


class ArtifactExpectation(ContractModel):
    """One indexed acceptance criterion's expected artifact identity facts."""

    criterion_index: int = Field(strict=True, ge=0, lt=_MAX_CHECKS)
    reference: ArtifactReference
    expected_sha256: _DIGEST
    expected_byte_count: int = Field(strict=True, ge=0, le=_MAX_CONTENT_BYTES)


class FixtureEvaluationPlan(ContractModel):
    """Explicit test-only expected artifact facts pinned to immutable Task input."""

    test_only: Literal[True]
    task_input_sha256: _DIGEST
    expectations: tuple[ArtifactExpectation, ...] = Field(min_length=1, max_length=_MAX_CHECKS)

    @field_validator("test_only", mode="before")
    @classmethod
    def require_literal_boolean(cls, value: object) -> object:
        if type(value) is not bool or value is not True:
            raise ValueError("test_only must be the boolean true")
        return value

    @model_validator(mode="after")
    def validate_criterion_order(self) -> FixtureEvaluationPlan:
        if tuple(item.criterion_index for item in self.expectations) != tuple(
            range(len(self.expectations))
        ):
            raise ValueError("criterion indices must be ordered and contiguous from zero")
        return self

    @property
    def plan_sha256(self) -> str:
        payload = _canonical_json(self.model_dump(mode="json"))
        return hashlib.sha256(payload.encode("ascii")).hexdigest()


class ArtifactCriterionResult(ContractModel):
    """Computed observed bytes for one complete artifact expectation."""

    expectation: ArtifactExpectation
    actual_sha256: _DIGEST
    actual_byte_count: int = Field(strict=True, ge=0, le=_MAX_CONTENT_BYTES)

    @property
    def passed(self) -> bool:
        return (
            self.actual_sha256 == self.expectation.expected_sha256
            and self.actual_byte_count == self.expectation.expected_byte_count
        )


class TaskEvaluationReport(ContractModel):
    """Immutable computed comparison facts; not authenticated acceptance authority."""

    evaluator_id: Literal["fixture-artifact-evaluator"] = _EVALUATOR_ID
    evaluator_version: Literal[1] = _EVALUATOR_VERSION
    project_id: OpaqueId
    task_id: OpaqueId
    snapshot_id: OpaqueId
    task_input_sha256: _DIGEST
    plan: FixtureEvaluationPlan
    results: tuple[ArtifactCriterionResult, ...] = Field(min_length=1, max_length=_MAX_CHECKS)
    evaluated_at: AwareUtcTimestamp

    @field_validator("evaluator_id", mode="before")
    @classmethod
    def require_exact_evaluator_id(cls, value: object) -> object:
        if type(value) is not str or value != _EVALUATOR_ID:
            raise ValueError("evaluator_id is unsupported")
        return value

    @field_validator("evaluator_version", mode="before")
    @classmethod
    def require_literal_integer_version(cls, value: object) -> object:
        if type(value) is not int or value != _EVALUATOR_VERSION:
            raise ValueError("evaluator_version must be the integer 1")
        return value

    @model_validator(mode="after")
    def validate_report_consistency(self) -> TaskEvaluationReport:
        if self.task_input_sha256 != self.plan.task_input_sha256:
            raise ValueError("report input digest does not match its evaluation plan")
        if len(self.results) != len(self.plan.expectations):
            raise ValueError("report results do not cover the evaluation plan")
        for result, expectation in zip(self.results, self.plan.expectations, strict=True):
            if result.expectation != expectation:
                raise ValueError("report results do not match plan order")
            if (
                expectation.reference.scope.project_id != self.project_id
                or expectation.reference.scope.task_id != self.task_id
            ):
                raise ValueError("report expectation belongs to another Project or Task")
        return self

    @property
    def passed(self) -> bool:
        return all(result.passed for result in self.results)

    @property
    def outcome(self) -> Literal["PASSED", "FAILED"]:
        return "PASSED" if self.passed else "FAILED"

    @property
    def plan_sha256(self) -> str:
        return self.plan.plan_sha256


class _TimestampInput(ContractModel):
    value: AwareUtcTimestamp


class _PinnedHistory:
    """Read-only exact metadata snapshot used through all verified reads."""

    def __init__(self, records: dict[tuple[str, str, str, str], ArtifactRecord]) -> None:
        self._records = records

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        return self._records.get(_reference_key(reference))


def task_evaluation_input_sha256(task: TaskRecord) -> str:
    """Hash canonical immutable Task inputs, excluding lifecycle and validation facts."""
    valid_task = _validate_task(task)
    payload = {
        "schema_version": valid_task.schema_version,
        "project_id": valid_task.project_id,
        "task_id": valid_task.task_id,
        "snapshot_id": valid_task.snapshot_id,
        "created_at": valid_task.model_dump(mode="json")["created_at"],
        "goal": valid_task.goal,
        "constraints": valid_task.constraints,
        "acceptance_criteria": valid_task.acceptance_criteria,
        "result_artifact_refs": [
            reference.model_dump(mode="json") for reference in valid_task.result_artifact_refs
        ],
    }
    return hashlib.sha256(_canonical_json(payload).encode("ascii")).hexdigest()


def evaluate_fixture_task(
    task: TaskRecord,
    plan: FixtureEvaluationPlan,
    history: ExecutionHistory,
    content_store: ArtifactContentStore,
    *,
    evaluated_at: datetime | str,
    fixture_test_only: bool = False,
) -> TaskEvaluationReport:
    """Compare actual verified artifact bytes to explicit fixture expectations."""
    if fixture_test_only is not True:
        raise EvaluationValidationError("fixture evaluation requires explicit test-only opt-in")
    valid_task = _validate_task(task)
    valid_plan = _validate_plan(plan)
    try:
        timestamp = _TimestampInput.model_validate({"value": evaluated_at}).value
    except (ValidationError, ValueError, TypeError) as error:
        raise EvaluationValidationError("evaluation time must be an aware timestamp") from error

    if valid_task.state not in {"RUNNING", "RECOVERING"}:
        raise EvaluationValidationError("Task state is not eligible for fixture evaluation")
    if not valid_task.acceptance_criteria or not valid_task.result_artifact_refs:
        raise EvaluationValidationError("Task requires acceptance criteria and result artifacts")
    if len(valid_plan.expectations) != len(valid_task.acceptance_criteria):
        raise EvaluationValidationError("plan must contain one check per acceptance criterion")
    if task_evaluation_input_sha256(valid_task) != valid_plan.task_input_sha256:
        raise EvaluationValidationError("evaluation plan is pinned to different Task inputs")

    declared = tuple(valid_task.result_artifact_refs)
    declared_keys = tuple(_reference_key(reference) for reference in declared)
    if len(set(declared_keys)) != len(declared_keys):
        raise EvaluationValidationError("Task result references contain duplicates")
    for reference in declared:
        if (
            reference.scope.project_id != valid_task.project_id
            or reference.scope.task_id != valid_task.task_id
        ):
            raise EvaluationValidationError("Task result reference has a different Project or Task")

    expectations_by_index = {
        expectation.criterion_index: expectation for expectation in valid_plan.expectations
    }
    if tuple(expectations_by_index) != tuple(range(len(valid_task.acceptance_criteria))):
        raise EvaluationValidationError("plan criterion coverage is incomplete")
    declared_set = set(declared_keys)
    checked_set: set[tuple[str, str, str, str]] = set()
    for expectation in valid_plan.expectations:
        key = _reference_key(expectation.reference)
        if key not in declared_set:
            raise EvaluationValidationError("plan contains an undeclared Task result reference")
        checked_set.add(key)
    if checked_set != declared_set:
        raise EvaluationValidationError("plan does not cover every Task result artifact")

    pinned: dict[tuple[str, str, str, str], ArtifactRecord] = {}
    total_bytes = 0
    for reference in declared:
        record = history.get_artifact(reference)
        if record is None:
            raise ArtifactHistoryError("Task result artifact is missing from history")
        valid_record = _validate_artifact_record(record)
        if (
            valid_record.artifact_id != reference.artifact_id
            or valid_record.scope != reference.scope
        ):
            raise ArtifactHistoryError("history returned a different artifact identity")
        if (
            valid_record.scope.project_id != valid_task.project_id
            or valid_record.scope.task_id != valid_task.task_id
        ):
            raise EvaluationValidationError("history artifact belongs to another Project or Task")
        if valid_record.byte_count > _MAX_CONTENT_BYTES or valid_record.locator != artifact_locator(
            valid_record.content_sha256
        ):
            raise ArtifactHistoryError("history returned invalid artifact metadata")
        pinned[_reference_key(reference)] = valid_record
        total_bytes += valid_record.byte_count
        if timestamp < valid_record.created_at:
            raise EvaluationValidationError("evaluation time precedes artifact creation")
    if total_bytes > _MAX_CONTENT_BYTES:
        raise EvaluationValidationError("actual Task result bytes exceed the evaluation budget")
    if timestamp < valid_task.updated_at:
        raise EvaluationValidationError("evaluation time precedes the Task update time")

    pinned_history = _PinnedHistory(pinned)
    observed: dict[tuple[str, str, str, str], tuple[str, int]] = {}
    for reference in declared:
        content = read_verified_artifact(reference, pinned_history, content_store)
        observed[_reference_key(reference)] = (hashlib.sha256(content).hexdigest(), len(content))
        del content

    results = tuple(
        ArtifactCriterionResult(
            expectation=expectation,
            actual_sha256=observed[_reference_key(expectation.reference)][0],
            actual_byte_count=observed[_reference_key(expectation.reference)][1],
        )
        for expectation in valid_plan.expectations
    )
    return TaskEvaluationReport(
        project_id=valid_task.project_id,
        task_id=valid_task.task_id,
        snapshot_id=valid_task.snapshot_id,
        task_input_sha256=valid_plan.task_input_sha256,
        plan=valid_plan,
        results=results,
        evaluated_at=timestamp,
    )


def _validate_task(task: TaskRecord) -> TaskRecord:
    if not isinstance(task, TaskRecord):
        raise TypeError("task must be a TaskRecord")
    try:
        return TaskRecord.model_validate_json(task.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise EvaluationValidationError("Task record is invalid") from error


def _validate_plan(plan: FixtureEvaluationPlan) -> FixtureEvaluationPlan:
    if not isinstance(plan, FixtureEvaluationPlan):
        raise TypeError("plan must be a FixtureEvaluationPlan")
    try:
        return FixtureEvaluationPlan.model_validate_json(plan.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise EvaluationValidationError("fixture evaluation plan is invalid") from error


def _validate_artifact_record(record: object) -> ArtifactRecord:
    if not isinstance(record, ArtifactRecord):
        raise ArtifactHistoryError("history returned invalid artifact metadata")
    try:
        return ArtifactRecord.model_validate_json(record.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ArtifactHistoryError("history returned invalid artifact metadata") from error


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _reference_key(reference: ArtifactReference) -> tuple[str, str, str, str]:
    return (
        reference.scope.project_id,
        reference.scope.task_id,
        reference.scope.run_id,
        reference.artifact_id,
    )


__all__ = [
    "ArtifactCriterionResult",
    "ArtifactExpectation",
    "EvaluationValidationError",
    "FixtureEvaluationPlan",
    "TaskEvaluationReport",
    "evaluate_fixture_task",
    "task_evaluation_input_sha256",
]
