"""Offline owner-side reconciliation for the Product submission queue."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import cast

import pytest

from agent_harness.contracts import (
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RunRecord,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.runtime.product_process_use_gate import (
    ProductProcessUseGate,
    ProductProcessUseGateError,
)
from agent_harness.runtime.product_submission_reconciliation import (
    ProductSubmissionReconciler,
    ProductSubmissionReconciliationError,
)
from agent_harness.state import (
    ExecutionStore,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
)
from agent_harness.state.product_submissions import (
    ProductSubmissionPage,
    ProductSubmissionPageCursor,
    ProductSubmissionReceipt,
    ProductSubmissionStore,
    StoredProductSubmission,
)

PROJECT = "project.reconcile"
GENERATION = "generation.one"
NOW = datetime(2026, 11, 9, 12, tzinfo=UTC)


def project() -> ProjectDefinition:
    return ProjectDefinition(
        project_id=PROJECT,
        config_revision=1,
        name="Reconciliation project",
        workspace_ref="task-workspace",
        project_type="software",
    )


def stored_submission(
    task_id: str = "task.one", sequence: int = 1, *, display_title: str | None = None
) -> StoredProductSubmission:
    request = ProductTaskSubmissionRequest(
        project_id=PROJECT,
        client_request_id=f"request.{task_id}",
        expected_project_revision=1,
        goal=f"Goal for {task_id}",
        acceptance_criteria=("The exact request is retained.",),
        constraints=("Use offline fakes.",),
        display_title=display_title,
    )
    receipt = ProductSubmissionReceipt(
        project_id=PROJECT,
        client_request_id=request.client_request_id,
        task_id=task_id,
        snapshot_id="snapshot.one",
        sequence=sequence,
        request_sha256=request.request_sha256,
        recorded_at=NOW,
        delivery_state="QUEUED",
    )
    return StoredProductSubmission(request=request, receipt=receipt)


def initial_records(
    stored: StoredProductSubmission,
) -> tuple[StoredTaskRecord, StoredExecutionBundle]:
    request = stored.request
    receipt = stored.receipt
    snapshot = ConfigurationSnapshot(
        snapshot_id=receipt.snapshot_id,
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.reconcile", revision=1, text="Offline test instructions."
        ),
        project=project(),
    )
    pending_task = TaskRecord(
        project_id=PROJECT,
        task_id=receipt.task_id,
        snapshot_id=receipt.snapshot_id,
        goal=request.goal,
        display_title=request.display_title,
        constraints=request.constraints,
        acceptance_criteria=request.acceptance_criteria,
        state="PENDING",
        created_at=NOW,
        updated_at=NOW,
        runner_kind="PRODUCT",
    )
    running_task = pending_task.model_copy(update={"state": "RUNNING"})
    scope = RunScope(project_id=PROJECT, task_id=receipt.task_id, run_id="run.1")
    head = StoredTaskRecord(
        storage_revision=2,
        task=running_task,
        current_run=scope,
        evaluation_plan_sha256="a" * 64,
    )
    bundle = StoredExecutionBundle(
        storage_revision=1,
        bundle=ExecutionBundle(
            snapshot=snapshot,
            task=pending_task,
            run=RunRecord(
                scope=scope,
                snapshot_id=receipt.snapshot_id,
                state="RUNNING",
                created_at=NOW,
                updated_at=NOW,
            ),
        ),
    )
    return head, bundle


class FakeLease:
    def __init__(self, gate: FakeGate) -> None:
        self.gate = gate

    @asynccontextmanager
    async def admission(self, generation: str) -> AsyncIterator[None]:
        if generation != self.gate.generation or self.gate.reject_admission:
            raise ProductProcessUseGateError("admission is closed")
        self.gate.in_admission = True
        try:
            yield
        finally:
            self.gate.in_admission = False


class FakeGate:
    def __init__(self, *, closed: bool = False, reject_admission: bool = False) -> None:
        self.generation = GENERATION
        self.closed = closed
        self.reject_admission = reject_admission
        self.in_admission = False
        self.releases = 0

    async def acquire_if_open(self, generation: str) -> FakeLease | None:
        assert generation == self.generation
        return None if self.closed else FakeLease(self)

    def release(self, lease: object) -> None:
        assert isinstance(lease, FakeLease) and lease.gate is self
        self.releases += 1


class FakeSubmissionStore:
    def __init__(self, rows: Sequence[StoredProductSubmission]) -> None:
        self.rows = list(rows)
        self.reads = 0
        self.mark_calls: list[tuple[str, int, str]] = []
        self.fail_mark_once = False

    def list_queued(
        self,
        project_id: str,
        *,
        page_size: int = 64,
        after: ProductSubmissionPageCursor | None = None,
    ) -> ProductSubmissionPage:
        self.reads += 1
        assert project_id == PROJECT
        assert page_size == 1
        queued = [row for row in self.rows if row.receipt.delivery_state == "QUEUED"]
        queued.sort(key=lambda row: row.receipt.sequence)
        items = tuple(queued[:page_size])
        return ProductSubmissionPage(
            project_id=project_id,
            items=items,
            through_sequence=max((row.receipt.sequence for row in self.rows), default=0),
        )

    def mark_reconciled(
        self, project_id: str, task_id: str, *, task_revision: int, initial_run_id: str
    ) -> StoredProductSubmission:
        if self.fail_mark_once:
            self.fail_mark_once = False
            raise RuntimeError("simulated marker failure before commit")
        self.mark_calls.append((task_id, task_revision, initial_run_id))
        row = next(row for row in self.rows if row.receipt.task_id == task_id)
        marked = row.model_copy(
            update={
                "receipt": row.receipt.model_copy(
                    update={
                        "delivery_state": "RECONCILED",
                        "task_revision": task_revision,
                        "initial_run_id": initial_run_id,
                        "reconciled_at": NOW,
                    }
                )
            }
        )
        self.rows[self.rows.index(row)] = marked
        return marked


class FakeTaskStore:
    def __init__(self) -> None:
        self.heads: dict[TaskKey, StoredTaskRecord] = {}

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        return self.heads.get(key)


class FakeExecutionStore:
    def __init__(self) -> None:
        self.bundles: dict[RunScope, StoredExecutionBundle] = {}

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
        return self.bundles.get(scope)


class FakeRunner:
    def __init__(
        self,
        task_store: FakeTaskStore,
        execution_store: FakeExecutionStore,
        *,
        bad_goal: bool = False,
        fail_after_task_once: bool = False,
    ) -> None:
        self.project_id = PROJECT
        self.task_store = task_store
        self.execution_store = execution_store
        self.bad_goal = bad_goal
        self.fail_after_task_once = fail_after_task_once
        self.calls: list[dict[str, object]] = []
        self.queue: FakeSubmissionStore | None = None

    async def submit(
        self,
        *,
        task_id: str,
        goal: str,
        acceptance_criteria: Sequence[str],
        snapshot_id: str,
        constraints: Sequence[str] = (),
        display_title: str | None = None,
    ) -> TaskKey:
        call: dict[str, object] = {
            "task_id": task_id,
            "goal": goal,
            "acceptance_criteria": tuple(acceptance_criteria),
            "snapshot_id": snapshot_id,
            "constraints": tuple(constraints),
        }
        if display_title is not None:
            call["display_title"] = display_title
        self.calls.append(call)
        stored = next(row for row in self._queue_rows if row.receipt.task_id == task_id)
        head, bundle = initial_records(stored)
        if self.bad_goal:
            head = head.model_copy(
                update={"task": head.task.model_copy(update={"goal": "Mismatched goal"})}
            )
        if display_title is not None:
            head = head.model_copy(
                update={"task": head.task.model_copy(update={"display_title": display_title})}
            )
        key = TaskKey(project_id=PROJECT, task_id=task_id)
        self.task_store.heads[key] = head
        if self.fail_after_task_once:
            self.fail_after_task_once = False
            raise RuntimeError("simulated response loss after Task creation")
        self.execution_store.bundles[bundle.bundle.run.scope] = bundle
        return key

    @property
    def _queue_rows(self) -> list[StoredProductSubmission]:
        if self.queue is None:
            raise RuntimeError("the submission queue has not been configured")
        return self.queue.rows


def make_reconciler(
    rows: Sequence[StoredProductSubmission],
    *,
    gate: FakeGate | None = None,
    runner: FakeRunner | None = None,
) -> tuple[
    ProductSubmissionReconciler,
    FakeSubmissionStore,
    FakeTaskStore,
    FakeExecutionStore,
    FakeRunner,
    FakeGate,
]:
    queue = FakeSubmissionStore(rows)
    tasks = runner.task_store if runner is not None else FakeTaskStore()
    execution = runner.execution_store if runner is not None else FakeExecutionStore()
    actual_gate = gate or FakeGate()
    actual_runner = runner or FakeRunner(tasks, execution)
    actual_runner.queue = queue
    reconciler = ProductSubmissionReconciler(
        project=project(),
        submission_store=cast(ProductSubmissionStore, queue),
        runner=actual_runner,
        task_store=cast(TaskStore, tasks),
        execution_store=cast(ExecutionStore, execution),
        process_use_gate=actual_gate,
        generation=GENERATION,
    )
    return reconciler, queue, tasks, execution, actual_runner, actual_gate


@pytest.mark.asyncio
async def test_idle_reads_queue_once_and_writes_nothing() -> None:
    reconciler, queue, tasks, execution, runner, gate = make_reconciler(())

    result = await reconciler.reconcile_one()

    assert result.status == "IDLE" and result.receipt is None
    assert queue.reads == 1 and not queue.mark_calls
    assert not runner.calls and not tasks.heads and not execution.bundles
    assert gate.releases == 1


@pytest.mark.asyncio
async def test_closed_gate_defers_without_reading_or_writing() -> None:
    row = stored_submission()
    reconciler, queue, tasks, execution, runner, gate = make_reconciler(
        (row,), gate=FakeGate(closed=True)
    )

    result = await reconciler.reconcile_one()

    assert result.status == "DEFERRED" and result.receipt is None
    assert queue.reads == 0 and not queue.mark_calls
    assert not runner.calls and not tasks.heads and not execution.bundles
    assert gate.releases == 0


@pytest.mark.asyncio
async def test_admission_closed_after_lease_defers_before_queue_read() -> None:
    row = stored_submission()
    gate = FakeGate(reject_admission=True)
    reconciler, queue, tasks, execution, runner, _ = make_reconciler((row,), gate=gate)

    result = await reconciler.reconcile_one()

    assert result.status == "DEFERRED"
    assert queue.reads == 0 and not queue.mark_calls
    assert not runner.calls and not tasks.heads and not execution.bundles
    assert gate.releases == 1


@pytest.mark.asyncio
async def test_real_generation_gate_drains_reconciliation_from_queue_read_through_marker() -> None:
    row = stored_submission()
    queue = FakeSubmissionStore((row,))
    tasks = FakeTaskStore()
    execution = FakeExecutionStore()
    entered = asyncio.Event()
    release = asyncio.Event()

    class WaitingRunner(FakeRunner):
        async def submit(
            self,
            *,
            task_id: str,
            goal: str,
            acceptance_criteria: Sequence[str],
            snapshot_id: str,
            constraints: Sequence[str] = (),
            display_title: str | None = None,
        ) -> TaskKey:
            entered.set()
            await release.wait()
            return await super().submit(
                task_id=task_id,
                goal=goal,
                acceptance_criteria=acceptance_criteria,
                snapshot_id=snapshot_id,
                constraints=constraints,
                display_title=display_title,
            )

    runner = WaitingRunner(tasks, execution)
    runner.queue = queue
    gate = ProductProcessUseGate(GENERATION)
    reconciler = ProductSubmissionReconciler(
        project=project(),
        submission_store=cast(ProductSubmissionStore, queue),
        runner=runner,
        task_store=cast(TaskStore, tasks),
        execution_store=cast(ExecutionStore, execution),
        process_use_gate=gate,
        generation=GENERATION,
    )

    reconciliation = asyncio.create_task(reconciler.reconcile_one())
    await asyncio.wait_for(entered.wait(), timeout=1)
    assert queue.reads == 1
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    close_admission = asyncio.create_task(gate.close_admission(GENERATION))
    await asyncio.sleep(0)
    assert gate.admission_closed
    assert not close_admission.done()

    release.set()
    result = await asyncio.wait_for(reconciliation, timeout=1)
    await asyncio.wait_for(close_admission, timeout=1)

    assert result.status == "RECONCILED"
    assert str(queue.rows[0].receipt.delivery_state) == "RECONCILED"
    assert len(tasks.heads) == 1 and len(execution.bundles) == 1
    assert not next(iter(execution.bundles.values())).bundle.steps


@pytest.mark.asyncio
async def test_reconciles_exact_inputs_and_marks_verified_task_and_initial_run() -> None:
    row = stored_submission()
    reconciler, queue, tasks, execution, runner, gate = make_reconciler((row,))

    result = await reconciler.reconcile_one()

    assert result.status == "RECONCILED" and result.receipt is not None
    assert result.receipt.delivery_state == "RECONCILED"
    assert result.receipt.task_revision == 2
    assert result.receipt.initial_run_id == "run.1"
    assert runner.calls == [
        {
            "task_id": row.receipt.task_id,
            "goal": row.request.goal,
            "acceptance_criteria": row.request.acceptance_criteria,
            "snapshot_id": row.receipt.snapshot_id,
            "constraints": row.request.constraints,
        }
    ]
    assert queue.mark_calls == [(row.receipt.task_id, 2, "run.1")]
    assert result.receipt is not None and result.receipt.delivery_state == "RECONCILED"
    assert gate.releases == 1


@pytest.mark.asyncio
async def test_reconciles_and_verifies_optional_display_title() -> None:
    row = stored_submission(display_title="Review the patch")
    reconciler, _queue, tasks, execution, runner, _gate = make_reconciler((row,))

    result = await reconciler.reconcile_one()

    assert result.status == "RECONCILED"
    assert runner.calls[0]["display_title"] == "Review the patch"
    stored = next(iter(tasks.heads.values()))
    bundle = next(iter(execution.bundles.values()))
    assert stored.task.display_title == "Review the patch"
    assert bundle.bundle.task.display_title == "Review the patch"


@pytest.mark.asyncio
async def test_each_call_handles_only_the_oldest_one_queued_record() -> None:
    first, second = stored_submission("task.first", 1), stored_submission("task.second", 2)
    reconciler, queue, _, _, runner, _ = make_reconciler((second, first))

    one = await reconciler.reconcile_one()
    two = await reconciler.reconcile_one()

    assert one.status == two.status == "RECONCILED"
    assert [call["task_id"] for call in runner.calls] == ["task.first", "task.second"]
    assert len(queue.mark_calls) == 2


@pytest.mark.asyncio
async def test_task_input_mismatch_surfaces_error_and_leaves_queue_queued() -> None:
    row = stored_submission()
    task_store = FakeTaskStore()
    execution = FakeExecutionStore()
    runner = FakeRunner(task_store, execution, bad_goal=True)
    reconciler, queue, _, _, _, _ = make_reconciler((row,), runner=runner)

    with pytest.raises(ProductSubmissionReconciliationError) as raised:
        await reconciler.reconcile_one()

    assert raised.value.phase == "task_verify"
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    assert not queue.mark_calls


@pytest.mark.asyncio
async def test_initial_run_mismatch_surfaces_error_and_leaves_queue_queued() -> None:
    row = stored_submission()
    reconciler, queue, tasks, execution, _, _ = make_reconciler((row,))
    task, bundle = initial_records(row)
    scope = task.current_run
    assert scope is not None
    execution.bundles[scope] = bundle.model_copy(
        update={"bundle": bundle.bundle.model_copy(update={"attempts": (object(),)})}
    )

    # Replace the fake runner with one that returns the already-installed exact Task without
    # repairing the deliberately corrupt authoritative execution record.
    async def submit(**kwargs: object) -> TaskKey:
        return task.key

    reconciler._runner.submit = submit  # type: ignore[method-assign]
    tasks.heads[task.key] = task

    with pytest.raises(ProductSubmissionReconciliationError) as raised:
        await reconciler.reconcile_one()

    assert raised.value.phase == "run_verify"
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    assert not queue.mark_calls


@pytest.mark.asyncio
async def test_noncanonical_initial_run_id_is_refused_even_with_matching_empty_bundle() -> None:
    row = stored_submission()
    reconciler, queue, tasks, execution, _, _ = make_reconciler((row,))
    head, bundle = initial_records(row)
    assert head.current_run is not None
    alternate_scope = RunScope(project_id=PROJECT, task_id=row.receipt.task_id, run_id="run.forged")
    alternate_head = head.model_copy(update={"current_run": alternate_scope})
    alternate_bundle = bundle.model_copy(
        update={
            "bundle": bundle.bundle.model_copy(
                update={"run": bundle.bundle.run.model_copy(update={"scope": alternate_scope})}
            )
        }
    )
    tasks.heads[head.key] = alternate_head
    execution.bundles[alternate_scope] = alternate_bundle

    async def submit(**kwargs: object) -> TaskKey:
        return head.key

    reconciler._runner.submit = submit  # type: ignore[method-assign]

    with pytest.raises(ProductSubmissionReconciliationError) as raised:
        await reconciler.reconcile_one()

    assert raised.value.phase == "task_verify"
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    assert not queue.mark_calls


@pytest.mark.asyncio
async def test_retry_after_partial_task_creation_finishes_same_task_and_run() -> None:
    row = stored_submission()
    task_store = FakeTaskStore()
    execution = FakeExecutionStore()
    runner = FakeRunner(task_store, execution, fail_after_task_once=True)
    reconciler, queue, _, _, _, _ = make_reconciler((row,), runner=runner)

    with pytest.raises(ProductSubmissionReconciliationError) as raised:
        await reconciler.reconcile_one()
    assert raised.value.phase == "runner_submit"
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    assert len(task_store.heads) == 1 and not execution.bundles

    result = await reconciler.reconcile_one()

    assert result.status == "RECONCILED"
    assert len(task_store.heads) == 1 and len(execution.bundles) == 1
    assert len(runner.calls) == 2
    assert result.receipt is not None and result.receipt.delivery_state == "RECONCILED"


@pytest.mark.asyncio
async def test_retry_after_task_and_run_creation_before_marker_converges() -> None:
    row = stored_submission()
    reconciler, queue, tasks, execution, runner, _ = make_reconciler((row,))
    queue.fail_mark_once = True
    key = TaskKey(project_id=PROJECT, task_id=row.receipt.task_id)

    with pytest.raises(ProductSubmissionReconciliationError) as raised:
        await reconciler.reconcile_one()

    assert raised.value.phase == "marker_write"
    assert queue.rows[0].receipt.delivery_state == "QUEUED"
    assert not queue.mark_calls
    committed_head = tasks.heads[key]
    scope = committed_head.current_run
    assert scope is not None
    committed_bundle = execution.bundles[scope]
    assert len(tasks.heads) == 1 and len(execution.bundles) == 1

    result = await reconciler.reconcile_one()

    assert result.status == "RECONCILED"
    assert tasks.heads[key] == committed_head
    assert execution.bundles[scope] == committed_bundle
    assert len(tasks.heads) == 1 and len(execution.bundles) == 1
    assert len(runner.calls) == 2
    assert queue.mark_calls == [(row.receipt.task_id, 2, "run.1")]
    assert result.receipt is not None and result.receipt.delivery_state == "RECONCILED"


def test_reconciliation_error_is_sanitized() -> None:
    error = ProductSubmissionReconciliationError("run_verify", "FakeStorageError")

    assert str(error) == (
        "Product submission reconciliation failed during run_verify (FakeStorageError)"
    )
    assert "secret" not in str(error)
