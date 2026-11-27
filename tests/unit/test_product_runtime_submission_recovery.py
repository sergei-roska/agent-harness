from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast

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
from agent_harness.contracts.evaluation import UserReviewPlan, product_task_input_sha256
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.core.product_runner_types import RecoveryOutcome
from agent_harness.runtime.product_recovery import _scan_bindings
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.execution import ExecutionStore, StoredExecutionBundle
from agent_harness.state.interfaces import ConfigurationStore
from agent_harness.state.product_submissions import (
    ProductSubmissionReceipt,
    ProductSubmissionStore,
    StoredProductSubmission,
)
from agent_harness.state.tasks import StoredTaskRecord, TaskKey, TaskPage

PROJECT = "project.submission.recovery"
TASK = "task.submission.recovery"
SNAPSHOT = "snapshot.submission.recovery"
CREATED = datetime(2026, 11, 9, 12, tzinfo=UTC)


def _queue(
    goal: str = "Keep the exact submitted inputs.", *, display_title: str | None = None
) -> StoredProductSubmission:
    request = ProductTaskSubmissionRequest(
        project_id=PROJECT,
        client_request_id="request.submission.recovery",
        expected_project_revision=1,
        goal=goal,
        acceptance_criteria=("No provider dispatch during submission reconciliation.",),
        constraints=("Use fake providers only.",),
        display_title=display_title,
    )
    return StoredProductSubmission(
        request=request,
        receipt=ProductSubmissionReceipt(
            project_id=PROJECT,
            client_request_id=request.client_request_id,
            task_id=TASK,
            snapshot_id=SNAPSHOT,
            sequence=1,
            request_sha256=request.request_sha256,
            recorded_at=CREATED,
            delivery_state="QUEUED",
        ),
    )


def _head(
    queued: StoredProductSubmission,
    *,
    state: str = "PENDING",
    current_run: RunScope | None = None,
) -> StoredTaskRecord:
    request = queued.request
    task = TaskRecord(
        project_id=PROJECT,
        task_id=TASK,
        snapshot_id=SNAPSHOT,
        goal=request.goal,
        display_title=request.display_title,
        constraints=request.constraints,
        acceptance_criteria=request.acceptance_criteria,
        state=state,  # type: ignore[arg-type]
        created_at=CREATED,
        updated_at=CREATED + (timedelta(seconds=2) if state == "RUNNING" else timedelta()),
        runner_kind="PRODUCT",
    )
    return StoredTaskRecord(
        storage_revision=2 if state == "RUNNING" else 1,
        task=task,
        current_run=current_run,
        evaluation_plan_sha256=UserReviewPlan(
            task_input_sha256=product_task_input_sha256(task)
        ).plan_sha256,
    )


def _bundle(head: StoredTaskRecord, *, run_state: str = "RUNNING") -> StoredExecutionBundle:
    request_time = CREATED + timedelta(seconds=1)
    snapshot = _snapshot()
    bundled_task = head.task.model_copy(update={"state": "PENDING", "updated_at": request_time})
    scope = RunScope(project_id=PROJECT, task_id=TASK, run_id="run.1")
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=bundled_task,
        run=RunRecord(
            scope=scope,
            snapshot_id=SNAPSHOT,
            state=run_state,  # type: ignore[arg-type]
            created_at=request_time,
            updated_at=request_time,
        ),
    )
    return StoredExecutionBundle(storage_revision=1, bundle=bundle)


def _snapshot() -> ConfigurationSnapshot:
    return ConfigurationSnapshot(
        snapshot_id=SNAPSHOT,
        created_at=CREATED,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.submission.recovery", revision=1, text="Offline only."
        ),
        project=ProjectDefinition(
            project_id=PROJECT,
            config_revision=1,
            name="Submission recovery test",
            workspace_ref="task-workspace",
            project_type="software",
        ),
    )


class _Tasks:
    def __init__(self, head: StoredTaskRecord) -> None:
        self.head = head

    def list_project_tasks(self, _project: str, *, after: object, page_size: int) -> TaskPage:
        assert after is None and page_size == 128
        return TaskPage(items=(self.head,))


class _Queue:
    def __init__(self, result: object) -> None:
        self.result = result

    def get_by_task(self, project_id: str, task_id: str) -> object:
        assert project_id == PROJECT and task_id == TASK
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Execution:
    def __init__(self, bundle: StoredExecutionBundle | Exception | None) -> None:
        self.bundle = bundle

    def get_run_bundle(self, _scope: RunScope) -> StoredExecutionBundle | None:
        if isinstance(self.bundle, Exception):
            raise self.bundle
        return self.bundle


class _Configuration:
    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None:
        if project_id != PROJECT or snapshot_id != SNAPSHOT:
            return None
        return _snapshot()


class _Runner:
    project_id = PROJECT
    role_id = "role.developer"

    def __init__(self) -> None:
        self.recovered: list[str] = []

    async def recover(self, key: TaskKey) -> RecoveryOutcome:
        self.recovered.append(key.task_id)
        return RecoveryOutcome(status="READY", task_state="PENDING")

    async def run(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery must not dispatch")

    async def due_quota_waits(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery must not observe quota")

    async def visit_due_quota_wait(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery must not visit a Task")


def _scan(
    head: StoredTaskRecord,
    queued: object,
    bundle: StoredExecutionBundle | Exception | None,
) -> tuple[Any, _Runner]:
    runner = _Runner()
    binding = ProductProjectBinding(
        project_id=PROJECT,
        role_id="role.developer",
        task_store=_Tasks(head),  # type: ignore[arg-type]
        runner=runner,
    )
    result = asyncio.run(
        _scan_bindings(
            (binding,),
            cast(ProductSubmissionStore, _Queue(queued)),
            cast(ExecutionStore, _Execution(bundle)),
            cast(ConfigurationStore, _Configuration()),
        )
    )
    return result, runner


@pytest.mark.parametrize("crash_point", ["task_only", "task_and_bundle", "running"])
def test_recovery_skips_each_exact_queued_submission_crash_point(crash_point: str) -> None:
    queued = _queue()
    if crash_point == "task_only":
        head = _head(queued)
        bundle = None
    elif crash_point == "task_and_bundle":
        head = _head(queued)
        bundle = _bundle(head)
    else:
        scope = RunScope(project_id=PROJECT, task_id=TASK, run_id="run.1")
        head = _head(queued, state="RUNNING", current_run=scope)
        bundle = _bundle(head)

    result, runner = _scan(head, queued, bundle)
    assert result.status == "READY"
    assert result.task_count == 1
    assert runner.recovered == []


@pytest.mark.parametrize(
    ("case", "queued_goal", "run_state"),
    [
        ("input_mismatch", "A different queued goal.", "RUNNING"),
        ("advanced_bundle", "Keep the exact submitted inputs.", "WAITING_FOR_APPROVAL"),
    ],
)
def test_recovery_refuses_mismatched_or_advanced_queued_lineage(
    case: str, queued_goal: str, run_state: str
) -> None:
    queued = _queue()
    if case == "input_mismatch":
        head = _head(queued)
        bundle = None
    else:
        scope = RunScope(project_id=PROJECT, task_id=TASK, run_id="run.1")
        head = _head(queued, state="RUNNING", current_run=scope)
        bundle = _bundle(head, run_state=run_state)
    if case == "input_mismatch":
        queued = _queue(queued_goal)

    result, runner = _scan(head, queued, bundle)
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_refuses_queued_title_mismatch() -> None:
    queued = _queue(display_title="Review the patch")
    head = _head(queued)
    mismatched_task = head.task.model_copy(update={"display_title": "Review another patch"})
    mismatched_head = head.model_copy(update={"task": mismatched_task})

    result, runner = _scan(mismatched_head, queued, None)

    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_fails_closed_when_submission_evidence_cannot_be_read() -> None:
    queued = _queue()
    head = _head(queued)
    result, runner = _scan(head, OSError("unavailable"), None)
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_fails_closed_when_initial_run_evidence_is_unreadable() -> None:
    queued = _queue()
    scope = RunScope(project_id=PROJECT, task_id=TASK, run_id="run.1")
    head = _head(queued, state="RUNNING", current_run=scope)
    result, runner = _scan(head, queued, OSError("unavailable"))
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_refuses_pending_task_with_current_run_pointer() -> None:
    queued = _queue()
    scope = RunScope(project_id=PROJECT, task_id=TASK, run_id="run.1")
    head = _head(queued, current_run=scope)
    result, runner = _scan(head, queued, _bundle(head))
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_refuses_malformed_queue_row_type() -> None:
    queued = _queue()
    head = _head(queued)
    result, runner = _scan(head, "not a stored submission", None)
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_checks_queued_lineage_before_skipping_fixture_tasks() -> None:
    queued = _queue()
    head = _head(queued)
    fixture_task = head.task.model_copy(update={"runner_kind": "FIXTURE"})
    fixture_head = head.model_copy(update={"task": fixture_task})
    result, runner = _scan(fixture_head, queued, None)
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []


def test_recovery_refuses_queued_receipt_for_terminal_task() -> None:
    queued = _queue()
    head = _head(queued)
    failed_at = CREATED + timedelta(seconds=1)
    terminal_task = head.task.model_copy(
        update={"state": "FAILED", "updated_at": failed_at, "finished_at": failed_at}
    )
    terminal_head = head.model_copy(update={"task": terminal_task})
    result, runner = _scan(terminal_head, queued, None)
    assert result.status == "GLOBAL_UNSAFE"
    assert runner.recovered == []
