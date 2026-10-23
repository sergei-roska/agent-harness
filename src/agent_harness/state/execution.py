"""Portable contracts for per-Run execution storage and artifact history."""

from __future__ import annotations

from typing import Protocol

from pydantic import Field

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.state.interfaces import StorageError


class StoredExecutionBundle(ContractModel):
    """A validated per-Run projection with its monotonic storage revision."""

    storage_revision: int = Field(strict=True, gt=0)
    bundle: ExecutionBundle

    @property
    def scope(self) -> RunScope:
        return self.bundle.run.scope


class ExecutionWriteRequest(ContractModel):
    """An idempotent, compare-and-swap request for one Run bundle."""

    write_id: OpaqueId
    bundle: ExecutionBundle
    expected_revision: int | None = Field(default=None, strict=True, gt=0)


class ExecutionWriteReceipt(ContractModel):
    """The exact committed record returned for an execution write."""

    write_id: OpaqueId
    stored: StoredExecutionBundle
    committed_at: AwareUtcTimestamp


def validate_execution_write_receipt(
    request: ExecutionWriteRequest, receipt: ExecutionWriteReceipt
) -> None:
    """Raise ValueError unless a receipt matches the requested immutable write."""
    if receipt.write_id != request.write_id:
        raise ValueError("receipt write_id does not match the request")
    if receipt.stored.bundle != request.bundle:
        raise ValueError("receipt bundle does not match the request")
    expected_revision = 1 if request.expected_revision is None else request.expected_revision + 1
    if receipt.stored.storage_revision != expected_revision:
        raise ValueError("receipt storage_revision is not the expected next revision")


class ExecutionStoreConflict(StorageError):
    """A write ID or expected storage revision conflicts with existing history."""


class ArtifactHistoryError(StorageError):
    """An artifact reference cannot be resolved to its exact recorded identity."""


class ExecutionHistory(Protocol):
    """Read-only lookup port for exact, scope-qualified artifact identities."""

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None: ...


class ExecutionRunHistory(Protocol):
    """Read-only lookup port for an exact scoped Run storage revision."""

    def get_run_revision(
        self, scope: RunScope, storage_revision: int
    ) -> ExecutionWriteReceipt | None: ...


class ExecutionStore(ExecutionHistory, Protocol):
    """Synchronous backend boundary; atomicity and replay behavior are backend duties."""

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None: ...

    def write_run_bundle(self, request: ExecutionWriteRequest) -> ExecutionWriteReceipt: ...


class ResolvedTaskArtifacts(ContractModel):
    """Artifacts resolved for a Task, retaining reference order and category."""

    result_artifacts: tuple[ArtifactRecord, ...] = ()
    validation_artifacts: tuple[ArtifactRecord, ...] = ()


def resolve_task_artifacts(task: TaskRecord, history: ExecutionHistory) -> ResolvedTaskArtifacts:
    """Resolve every Task artifact reference by exact ID and producing scope."""

    def resolve(references: tuple[ArtifactReference, ...]) -> tuple[ArtifactRecord, ...]:
        resolved: list[ArtifactRecord] = []
        for reference in references:
            if (
                reference.scope.project_id != task.project_id
                or reference.scope.task_id != task.task_id
            ):
                raise ArtifactHistoryError(
                    "Task artifact reference belongs to another Project or Task"
                )
            artifact = history.get_artifact(reference)
            if artifact is None:
                raise ArtifactHistoryError("Task artifact reference is missing from history")
            if artifact.artifact_id != reference.artifact_id or artifact.scope != reference.scope:
                raise ArtifactHistoryError("history returned a different artifact identity")
            resolved.append(artifact)
        return tuple(resolved)

    return ResolvedTaskArtifacts(
        result_artifacts=resolve(task.result_artifact_refs),
        validation_artifacts=resolve(task.validation_artifact_refs),
    )


__all__ = [
    "ArtifactHistoryError",
    "ExecutionHistory",
    "ExecutionRunHistory",
    "ExecutionStore",
    "ExecutionStoreConflict",
    "ExecutionWriteReceipt",
    "ExecutionWriteRequest",
    "ResolvedTaskArtifacts",
    "StoredExecutionBundle",
    "resolve_task_artifacts",
    "validate_execution_write_receipt",
]
