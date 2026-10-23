"""Pure evaluation plan, report and canonical report-byte contracts."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError, field_validator, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import ArtifactReference, TaskRecord

_MAX_CHECKS = 64
_MAX_CONTENT_BYTES = 16_777_216
_MAX_REPORT_BYTES = 1_048_576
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


def encode_evaluation_report(report: TaskEvaluationReport) -> bytes:
    """Return deterministic compact sorted-key ASCII JSON bytes for one report."""
    if not isinstance(report, TaskEvaluationReport):
        raise TypeError("report must be a TaskEvaluationReport")
    try:
        valid = TaskEvaluationReport.model_validate_json(report.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("report is not a valid TaskEvaluationReport") from error
    encoded = _canonical_json(valid.model_dump(mode="json")).encode("ascii")
    if len(encoded) > _MAX_REPORT_BYTES:
        raise ValueError("encoded evaluation report exceeds the 1 MiB bound")
    return encoded


def decode_evaluation_report(content: bytes) -> TaskEvaluationReport:
    """Strictly decode canonical report bytes; reject anything that is not byte-identical."""
    if type(content) is not bytes:
        raise TypeError("content must be bytes")
    if len(content) > _MAX_REPORT_BYTES:
        raise ValueError("evaluation report exceeds the 1 MiB bound")
    try:
        text = content.decode("utf-8")
        json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        report = TaskEvaluationReport.model_validate_json(text)
    except (UnicodeError, ValidationError, ValueError, RecursionError) as error:
        raise ValueError("content is not a valid evaluation report") from error
    if encode_evaluation_report(report) != content:
        raise ValueError("evaluation report bytes are not in canonical form")
    return report


def _validate_task(task: TaskRecord) -> TaskRecord:
    if not isinstance(task, TaskRecord):
        raise TypeError("task must be a TaskRecord")
    try:
        return TaskRecord.model_validate_json(task.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise EvaluationValidationError("Task record is invalid") from error


def _canonical_json(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number is not allowed: {value}")


__all__ = [
    "ArtifactCriterionResult",
    "ArtifactExpectation",
    "EvaluationValidationError",
    "FixtureEvaluationPlan",
    "TaskEvaluationReport",
    "decode_evaluation_report",
    "encode_evaluation_report",
    "task_evaluation_input_sha256",
]
