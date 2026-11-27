"""One-record Product submission queue reconciliation under owner admission."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from agent_harness.contracts import ProjectDefinition, RunScope
from agent_harness.contracts.execution import ExecutionBundle
from agent_harness.core.product_runner_types import ProductRunnerError
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGateError
from agent_harness.state import (
    ExecutionStore,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
)
from agent_harness.state.product_submissions import (
    ProductSubmissionPage,
    ProductSubmissionReceipt,
    ProductSubmissionStore,
    StoredProductSubmission,
)


class ProductSubmissionRunnerPort(Protocol):
    """The idempotent creation call; dispatch and recovery are intentionally absent."""

    @property
    def project_id(self) -> str: ...

    async def submit(
        self,
        *,
        task_id: str,
        goal: str,
        acceptance_criteria: Sequence[str],
        snapshot_id: str,
        constraints: Sequence[str] = (),
        display_title: str | None = None,
    ) -> TaskKey: ...


class ProductSubmissionLease(Protocol):
    """One generation lifetime with a STOP-serialized queue reconciliation section."""

    def admission(self, generation: str) -> AbstractAsyncContextManager[None]: ...


class ProductSubmissionGate(Protocol):
    """Only the admission methods needed by submission reconciliation."""

    @property
    def generation(self) -> str: ...

    async def acquire_if_open(self, generation: str) -> ProductSubmissionLease | None: ...

    def release(self, lease: ProductSubmissionLease) -> None: ...


ProductSubmissionReconciliationStatus = Literal["DEFERRED", "IDLE", "RECONCILED"]
_INITIAL_RUN_ID = "run.1"


@dataclass(frozen=True)
class ProductSubmissionReconciliationOutcome:
    """One bounded reconciliation result; at most one receipt is returned."""

    status: ProductSubmissionReconciliationStatus
    receipt: ProductSubmissionReceipt | None = None


class ProductSubmissionReconciliationError(ProductRunnerError):
    """A sanitized reconciliation failure.

    Queue, Task, Run or pre-marker failures leave the delivery queued. A marker failure can have
    an uncertain commit result, so callers must inspect the durable receipt before retrying.
    """

    def __init__(self, phase: str, cause_type: str) -> None:
        self.phase = phase
        self.cause_type = cause_type[:64]
        super().__init__(
            f"Product submission reconciliation failed during {phase} ({self.cause_type})"
        )


class _EvidenceMismatch(Exception):
    """An authoritative Task or Run did not match the retained submission."""


class ProductSubmissionReconciler:
    """Reconcile at most the oldest queued submission inside one owner admission section."""

    def __init__(
        self,
        *,
        project: ProjectDefinition,
        submission_store: ProductSubmissionStore,
        runner: ProductSubmissionRunnerPort,
        task_store: TaskStore,
        execution_store: ExecutionStore,
        process_use_gate: ProductSubmissionGate,
        generation: str,
    ) -> None:
        if not isinstance(project, ProjectDefinition):
            raise ValueError("project must be a ProjectDefinition")
        if not isinstance(generation, str) or not generation:
            raise ValueError("generation must be non-empty")
        try:
            runner_project_id = runner.project_id
        except (AttributeError, TypeError) as error:
            raise ValueError("runner Project binding is invalid") from error
        if runner_project_id != project.project_id:
            raise ValueError("runner Project does not match the reconciler Project")
        if process_use_gate.generation != generation:
            raise ValueError("process-use gate generation does not match the reconciler")
        self._project = project
        self._submissions = submission_store
        self._runner = runner
        self._tasks = task_store
        self._execution = execution_store
        self._gate = process_use_gate
        self._generation = generation

    async def reconcile_one(self) -> ProductSubmissionReconciliationOutcome:
        """Read and reconcile one oldest queued request, or defer before touching the queue."""
        try:
            lease = await self._gate.acquire_if_open(self._generation)
        except Exception as error:
            raise ProductSubmissionReconciliationError("lease", type(error).__name__) from error
        if lease is None:
            return ProductSubmissionReconciliationOutcome(status="DEFERRED")

        admitted = False
        try:
            try:
                async with lease.admission(self._generation):
                    admitted = True
                    return await self._reconcile_admitted()
            except Exception as error:
                if not admitted and isinstance(error, ProductProcessUseGateError):
                    return ProductSubmissionReconciliationOutcome(status="DEFERRED")
                if isinstance(error, ProductSubmissionReconciliationError):
                    raise
                raise ProductSubmissionReconciliationError(
                    "reconcile", type(error).__name__
                ) from error
        finally:
            try:
                self._gate.release(lease)
            except Exception as error:
                raise ProductSubmissionReconciliationError(
                    "lease_release", type(error).__name__
                ) from error

    async def _reconcile_admitted(self) -> ProductSubmissionReconciliationOutcome:
        phase = "queue_read"
        try:
            page = self._submissions.list_queued(self._project.project_id, page_size=1)
            stored = self._first_queued(page)
            if stored is None:
                return ProductSubmissionReconciliationOutcome(status="IDLE")

            phase = "runner_submit"
            request = stored.request
            receipt = stored.receipt
            if request.display_title is None:
                returned_key = await self._runner.submit(
                    task_id=receipt.task_id,
                    goal=request.goal,
                    acceptance_criteria=request.acceptance_criteria,
                    constraints=request.constraints,
                    snapshot_id=receipt.snapshot_id,
                )
            else:
                returned_key = await self._runner.submit(
                    task_id=receipt.task_id,
                    goal=request.goal,
                    acceptance_criteria=request.acceptance_criteria,
                    constraints=request.constraints,
                    snapshot_id=receipt.snapshot_id,
                    display_title=request.display_title,
                )
            key = TaskKey(project_id=self._project.project_id, task_id=receipt.task_id)
            if returned_key != key:
                raise _EvidenceMismatch("runner returned a different Task key")

            phase = "task_verify"
            head = self._tasks.get_task(key)
            self._verify_task(head, stored)
            assert head is not None and head.current_run is not None

            phase = "run_verify"
            bundle = self._execution.get_run_bundle(head.current_run)
            self._verify_initial_run(bundle, head, stored)
            assert bundle is not None

            phase = "marker_write"
            marked = self._submissions.mark_reconciled(
                self._project.project_id,
                receipt.task_id,
                task_revision=head.storage_revision,
                initial_run_id=head.current_run.run_id,
            )
            self._verify_marker(marked, stored, head)
            return ProductSubmissionReconciliationOutcome(
                status="RECONCILED", receipt=marked.receipt
            )
        except Exception as error:
            if isinstance(error, ProductSubmissionReconciliationError):
                raise
            raise ProductSubmissionReconciliationError(phase, type(error).__name__) from error

    def _first_queued(self, page: ProductSubmissionPage) -> StoredProductSubmission | None:
        if (
            not isinstance(page, ProductSubmissionPage)
            or page.project_id != self._project.project_id
        ):
            raise _EvidenceMismatch("queue page Project does not match")
        if len(page.items) > 1:
            raise _EvidenceMismatch("queue returned more than one record")
        if not page.items:
            return None
        stored = page.items[0]
        if (
            stored.request.project_id != self._project.project_id
            or stored.receipt.project_id != self._project.project_id
            or stored.receipt.delivery_state != "QUEUED"
        ):
            raise _EvidenceMismatch("queue record is not a queued Project record")
        return stored

    def _verify_task(self, head: StoredTaskRecord | None, stored: StoredProductSubmission) -> None:
        request = stored.request
        receipt = stored.receipt
        if head is None:
            raise _EvidenceMismatch("submitted Task is missing")
        task = head.task
        if (
            head.key != TaskKey(project_id=self._project.project_id, task_id=receipt.task_id)
            or task.runner_kind != "PRODUCT"
            or task.project_id != self._project.project_id
            or task.task_id != receipt.task_id
            or task.snapshot_id != receipt.snapshot_id
            or task.goal != request.goal
            or task.display_title != request.display_title
            or task.constraints != request.constraints
            or task.acceptance_criteria != request.acceptance_criteria
            or task.state != "RUNNING"
            or task.finished_at is not None
            or head.current_run is None
            or head.current_run.project_id != self._project.project_id
            or head.current_run.task_id != receipt.task_id
            or head.current_run.run_id != _INITIAL_RUN_ID
        ):
            raise _EvidenceMismatch("Task identity, inputs or initial state differ")

    def _verify_initial_run(
        self,
        bundle: object,
        head: StoredTaskRecord,
        stored: StoredProductSubmission,
    ) -> None:
        if not isinstance(bundle, StoredExecutionBundle):
            raise _EvidenceMismatch("initial Run bundle is missing")
        actual = bundle.bundle
        if not isinstance(actual, ExecutionBundle):
            raise _EvidenceMismatch("initial Run bundle has an unsupported type")
        task = actual.task
        run = actual.run
        request = stored.request
        receipt = stored.receipt
        expected_scope = RunScope(
            project_id=self._project.project_id,
            task_id=receipt.task_id,
            run_id=_INITIAL_RUN_ID,
        )
        if (
            run.scope != expected_scope
            or run.snapshot_id != receipt.snapshot_id
            or run.state != "RUNNING"
            or run.finished_at is not None
            or actual.snapshot.snapshot_id != receipt.snapshot_id
            or actual.snapshot.project.project_id != self._project.project_id
            or task.project_id != self._project.project_id
            or task.task_id != receipt.task_id
            or task.snapshot_id != receipt.snapshot_id
            or task.created_at != head.task.created_at
            or task.runner_kind != "PRODUCT"
            or task.goal != request.goal
            or task.display_title != request.display_title
            or task.constraints != request.constraints
            or task.acceptance_criteria != request.acceptance_criteria
            or task.state != "PENDING"
            or task.finished_at is not None
            or actual.steps
            or actual.attempts
            or actual.actions
            or actual.approvals
            or actual.artifacts
        ):
            raise _EvidenceMismatch("Run is not the exact initial Run for this submission")

    def _verify_marker(
        self,
        marked: StoredProductSubmission,
        original: StoredProductSubmission,
        head: StoredTaskRecord,
    ) -> None:
        receipt = marked.receipt
        if (
            marked.request != original.request
            or receipt.project_id != self._project.project_id
            or receipt.task_id != original.receipt.task_id
            or receipt.client_request_id != original.receipt.client_request_id
            or receipt.snapshot_id != original.receipt.snapshot_id
            or receipt.request_sha256 != original.receipt.request_sha256
            or receipt.delivery_state != "RECONCILED"
            or receipt.task_revision != head.storage_revision
            or head.current_run is None
            or receipt.initial_run_id != head.current_run.run_id
            or receipt.reconciled_at is None
        ):
            raise _EvidenceMismatch("reconciliation receipt does not match verified evidence")


__all__ = [
    "ProductSubmissionReconciliationError",
    "ProductSubmissionReconciliationOutcome",
    "ProductSubmissionReconciliationStatus",
    "ProductSubmissionReconciler",
]
