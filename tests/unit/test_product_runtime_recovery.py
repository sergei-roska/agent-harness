from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from agent_harness.contracts.execution import TaskRecord
from agent_harness.core.product_runner_types import RecoveryOutcome
from agent_harness.runtime.product_recovery import ProductRecoveryAssessment, _scan_bindings
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.tasks import StoredTaskRecord, TaskKey, TaskPage, TaskPageCursor

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_CREATED_AT_US = int(_NOW.timestamp() * 1_000_000)


def _record(project_id: str, task_id: str) -> StoredTaskRecord:
    return StoredTaskRecord(
        storage_revision=1,
        task=TaskRecord(
            task_id=task_id,
            project_id=project_id,
            snapshot_id="snapshot.one",
            goal="Recover interrupted work",
            state="PENDING",
            created_at=_NOW,
            updated_at=_NOW,
            runner_kind="PRODUCT",
        ),
    )


def _cursor(project_id: str, task_id: str) -> TaskPageCursor:
    return TaskPageCursor(
        project_id=project_id,
        created_at_us=_CREATED_AT_US,
        task_id=task_id,
    )


class _PageStore:
    def __init__(self, pages: dict[TaskPageCursor | None, TaskPage | Exception]) -> None:
        self.pages = pages
        self.calls: list[TaskPageCursor | None] = []

    def list_project_tasks(
        self, project_id: str, *, after: TaskPageCursor | None, page_size: int
    ) -> TaskPage:
        assert page_size == 128
        self.calls.append(after)
        result = self.pages[after]
        if isinstance(result, Exception):
            raise result
        return result


class _RecoveryOnlyRunner:
    def __init__(self, project_id: str, task_ids: list[str]) -> None:
        self.project_id = project_id
        self.role_id = "role.developer"
        self.task_ids = task_ids

    async def recover(self, key: TaskKey) -> RecoveryOutcome:
        assert key.project_id == self.project_id
        self.task_ids.append(key.task_id)
        return RecoveryOutcome(status="READY", task_state="PENDING")

    async def run(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan called forward run")

    async def due_quota_waits(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan observed quota waits")

    async def visit_due_quota_wait(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recovery scan visited a quota wait")


def _binding(
    project_id: str,
    store: _PageStore,
    task_ids: list[str],
) -> ProductProjectBinding:
    return ProductProjectBinding(
        project_id=project_id,
        role_id="role.developer",
        task_store=store,  # type: ignore[arg-type]
        runner=_RecoveryOnlyRunner(project_id, task_ids),
    )


def test_recovery_scan_reads_every_page_from_each_project_without_forward_calls() -> None:
    alpha_one = _record("project.alpha", "task.alpha.one")
    alpha_two = _record("project.alpha", "task.alpha.two")
    beta_one = _record("project.beta", "task.beta.one")
    alpha_cursor = _cursor("project.alpha", "task.alpha.one")
    alpha_pages = _PageStore(
        {
            None: TaskPage(items=(alpha_one,), next_cursor=alpha_cursor),
            alpha_cursor: TaskPage(items=(alpha_two,)),
        }
    )
    beta_pages = _PageStore({None: TaskPage(items=(beta_one,))})
    visited: list[str] = []

    result = asyncio.run(
        _scan_bindings(
            (
                _binding("project.alpha", alpha_pages, visited),
                _binding("project.beta", beta_pages, visited),
            )
        )
    )

    assert result == ProductRecoveryAssessment("READY", task_count=3)
    assert alpha_pages.calls == [None, alpha_cursor]
    assert beta_pages.calls == [None]
    assert visited == ["task.alpha.one", "task.alpha.two", "task.beta.one"]


def test_recovery_scan_page_failure_is_globally_unsafe() -> None:
    cursor = _cursor("project.alpha", "task.alpha.one")
    store = _PageStore(
        {
            None: TaskPage(
                items=(_record("project.alpha", "task.alpha.one"),),
                next_cursor=cursor,
            ),
            cursor: RuntimeError("page unavailable"),
        }
    )
    visited: list[str] = []

    result = asyncio.run(_scan_bindings((_binding("project.alpha", store, visited),)))

    assert result.status == "GLOBAL_UNSAFE"
    assert store.calls == [None, cursor]
    assert visited == ["task.alpha.one"]


def test_recovery_scan_rejects_nonadvancing_cursor() -> None:
    first = _record("project.alpha", "task.alpha.two")
    second = _record("project.alpha", "task.alpha.one")
    first_cursor = _cursor("project.alpha", "task.alpha.two")
    second_cursor = _cursor("project.alpha", "task.alpha.one")
    store = _PageStore(
        {
            None: TaskPage(items=(first,), next_cursor=first_cursor),
            first_cursor: TaskPage(items=(second,), next_cursor=second_cursor),
        }
    )
    visited: list[str] = []

    result = asyncio.run(_scan_bindings((_binding("project.alpha", store, visited),)))

    assert result.status == "GLOBAL_UNSAFE"
    assert visited == ["task.alpha.two"]
