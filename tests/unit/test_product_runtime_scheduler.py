from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any, Literal, cast

import pytest

from agent_harness.contracts import TaskRecord
from agent_harness.core.product_runner_types import RecoveryOutcome, RunnerOutcome
from agent_harness.core.product_runner_waits import QuotaWaitPage
from agent_harness.runtime.product_scheduler import (
    ProductProjectBinding,
    ProductRuntimeScheduler,
    ProductSchedulerInvalidInput,
    ProductSchedulerPageError,
)
from agent_harness.state import (
    StoredTaskRecord,
    TaskKey,
    TaskPage,
    TaskPageCursor,
    TaskWriteReceipt,
    TaskWriteRequest,
)

NOW = datetime(2026, 11, 6, 12, tzinfo=UTC)


def stored_task(
    task_id: str,
    *,
    project_id: str = "project.one",
    state: str = "RUNNING",
    runner_kind: str = "PRODUCT",
    created_at: datetime = NOW,
) -> StoredTaskRecord:
    task = TaskRecord(
        task_id=task_id,
        project_id=project_id,
        snapshot_id="snapshot.one",
        goal="Finish the requested work.",
        state=state,  # type: ignore[arg-type]
        runner_kind=runner_kind,  # type: ignore[arg-type]
        created_at=created_at,
        updated_at=created_at,
    )
    return StoredTaskRecord(storage_revision=1, task=task)


def cursor_for(record: StoredTaskRecord) -> TaskPageCursor:
    return TaskPageCursor(
        project_id=record.task.project_id,
        created_at_us=int(record.task.created_at.timestamp() * 1_000_000),
        task_id=record.task.task_id,
    )


class FakeTaskStore:
    def __init__(self, pages: dict[TaskPageCursor | None, TaskPage | Exception]) -> None:
        self.pages: dict[TaskPageCursor | None, TaskPage | Exception] = dict(pages)
        self.calls: list[tuple[str, TaskPageCursor | None, int]] = []

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        raise NotImplementedError

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None:
        raise NotImplementedError

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt:
        raise NotImplementedError

    def list_project_tasks(
        self, project_id: str, *, after: TaskPageCursor | None, page_size: int
    ) -> TaskPage:
        self.calls.append((project_id, after, page_size))
        result = self.pages[after]
        if isinstance(result, Exception):
            raise result
        return result


class FakeRunner:
    def __init__(
        self,
        due_pages: dict[TaskPageCursor | None, QuotaWaitPage | Exception] | None = None,
        *,
        project_id: str = "project.one",
        role_id: str = "role.dev",
        recover_status: Literal["READY", "RECOVERING"] = "READY",
    ) -> None:
        self.due_pages: dict[TaskPageCursor | None, QuotaWaitPage | Exception] = (
            dict(due_pages)
            if due_pages is not None
            else {None: QuotaWaitPage(task_keys=(), next_cursor=None)}
        )
        self.recover_status = recover_status
        self.project_id = project_id
        self.role_id = role_id
        self.due_calls: list[tuple[datetime, TaskPageCursor | None, int]] = []
        self.recover_calls: list[TaskKey] = []
        self.run_calls: list[tuple[TaskKey, asyncio.Event | None]] = []
        self.due_visit_calls: list[tuple[TaskKey, asyncio.Event | None]] = []
        self.observer_calls = 0
        self.events: list[tuple[str, TaskKey]] = []

    async def due_quota_waits(
        self, now: datetime, *, after: TaskPageCursor | None = None, page_size: int = 128
    ) -> QuotaWaitPage:
        self.due_calls.append((now, after, page_size))
        result = self.due_pages[after]
        if isinstance(result, Exception):
            raise result
        return result

    async def recover(self, key: TaskKey) -> RecoveryOutcome:
        self.recover_calls.append(key)
        self.events.append(("recover", key))
        if self.recover_status == "READY":
            return RecoveryOutcome(status="READY", task_state="RUNNING")
        return RecoveryOutcome(status="RECOVERING", task_state="RECOVERING")

    async def run(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome:
        self.run_calls.append((key, cancellation))
        self.events.append(("run", key))
        return RunnerOutcome(status="WAITING_FOR_QUOTA", task_state="WAITING_FOR_QUOTA")

    async def visit_due_quota_wait(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome | None:
        self.due_visit_calls.append((key, cancellation))
        self.events.append(("due_visit", key))
        return RunnerOutcome(status="WAITING_FOR_QUOTA", task_state="WAITING_FOR_QUOTA")


def make_scheduler(
    store: FakeTaskStore,
    runner: FakeRunner,
    *,
    project_id: str = "project.one",
    page_size: int = 2,
    active: Any = None,
) -> ProductRuntimeScheduler:
    return ProductRuntimeScheduler(
        [binding(project_id, store, runner)],
        owner_is_active=active if active is not None else (lambda: True),
        page_size=page_size,
    )


def binding(
    project_id: str, store: FakeTaskStore, runner: FakeRunner, role_id: str = "role.dev"
) -> ProductProjectBinding:
    return ProductProjectBinding(project_id, role_id, store, runner)


def page(
    items: tuple[StoredTaskRecord, ...], *, next_cursor: TaskPageCursor | None = None
) -> TaskPage:
    return TaskPage(items=items, next_cursor=next_cursor)


def test_bindings_are_explicit_unique_bounded_and_page_size_is_validated() -> None:
    store = FakeTaskStore({None: page(())})
    runner = FakeRunner()
    with pytest.raises(ProductSchedulerInvalidInput, match="1 through 16"):
        ProductRuntimeScheduler([], owner_is_active=lambda: True)
    with pytest.raises(ProductSchedulerInvalidInput, match="unique"):
        ProductRuntimeScheduler(
            [binding("project.one", store, runner)] * 2,
            owner_is_active=lambda: True,
        )
    with pytest.raises(ProductSchedulerInvalidInput, match="page_size"):
        ProductRuntimeScheduler(
            [binding("project.one", store, runner)],
            owner_is_active=lambda: True,
            page_size=0,
        )
    with pytest.raises(ProductSchedulerInvalidInput, match="1 through 16"):
        ProductRuntimeScheduler(
            [
                binding(
                    f"project.{index:02d}", store, FakeRunner(project_id=f"project.{index:02d}")
                )
                for index in range(17)
            ],
            owner_is_active=lambda: True,
        )
    with pytest.raises(ProductSchedulerInvalidInput, match="project_id"):
        ProductProjectBinding(" bad id ", "role.dev", store, runner)
    with pytest.raises(ProductSchedulerInvalidInput, match="role_id"):
        ProductProjectBinding("project.one", "not valid", store, runner)
    with pytest.raises(ProductSchedulerInvalidInput, match="runner Project"):
        ProductProjectBinding("project.two", "role.dev", store, runner)
    with pytest.raises(ProductSchedulerInvalidInput, match="runner Role"):
        ProductProjectBinding("project.one", "role.other", store, runner)


async def test_runnable_page_filters_non_product_and_non_runnable_tasks() -> None:
    records = (
        stored_task("task.01", state="RUNNING"),
        stored_task("task.02", state="RECOVERING"),
        stored_task("task.03", state="WAITING_FOR_APPROVAL"),
        stored_task("task.04", state="RUNNING", runner_kind="FIXTURE"),
    )
    store = FakeTaskStore({None: page(records)})
    runner = FakeRunner()
    scheduler = make_scheduler(store, runner, page_size=4)

    first = await scheduler.run_one(NOW)
    await scheduler.run_one(NOW)
    second = await scheduler.run_one(NOW)

    assert first.task_key == TaskKey(project_id="project.one", task_id="task.01")
    assert second.task_key == TaskKey(project_id="project.one", task_id="task.02")
    assert runner.events[:4] == [
        ("recover", first.task_key),
        ("run", first.task_key),
        ("recover", second.task_key),
        ("run", second.task_key),
    ]
    assert len(runner.run_calls) == 2
    assert len(runner.due_visit_calls) == 0
    assert store.calls == [("project.one", None, 4)]
    assert runner.observer_calls == 0


async def test_two_lanes_and_projects_get_round_robin_turns() -> None:
    first = stored_task("task.a", project_id="project.one")
    second = stored_task("task.b", project_id="project.two")
    store_a = FakeTaskStore({None: page((first,))})
    store_b = FakeTaskStore({None: page((second,))})
    runner_a = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(TaskKey(project_id="project.one", task_id="task.qa"),),
                next_cursor=None,
            )
        }
    )
    runner_b = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(TaskKey(project_id="project.two", task_id="task.qb"),),
                next_cursor=None,
            )
        },
        project_id="project.two",
    )
    scheduler = ProductRuntimeScheduler(
        [
            binding("project.one", store_a, runner_a),
            binding("project.two", store_b, runner_b),
        ],
        owner_is_active=lambda: True,
    )

    turns = [await scheduler.run_one(NOW) for _ in range(4)]

    assert [(turn.project_id, turn.lane) for turn in turns] == [
        ("project.one", "RUNNABLE"),
        ("project.two", "QUOTA_WAIT"),
        ("project.one", "QUOTA_WAIT"),
        ("project.two", "RUNNABLE"),
    ]
    assert [turn.task_key.task_id for turn in turns if turn.task_key is not None] == [
        "task.a",
        "task.qb",
        "task.qa",
        "task.b",
    ]


async def test_recovering_candidate_does_not_block_other_lanes_or_projects() -> None:
    store_a = FakeTaskStore({None: page((stored_task("task.a", project_id="project.one"),))})
    store_b = FakeTaskStore({None: page((stored_task("task.b", project_id="project.two"),))})
    runner_a = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(TaskKey(project_id="project.one", task_id="task.qa"),),
                next_cursor=None,
            )
        },
        recover_status="RECOVERING",
    )
    runner_b = FakeRunner(project_id="project.two")
    scheduler = ProductRuntimeScheduler(
        [
            binding("project.one", store_a, runner_a),
            binding("project.two", store_b, runner_b),
        ],
        owner_is_active=lambda: True,
    )

    first, second, third, fourth = [await scheduler.run_one(NOW) for _ in range(4)]

    assert first.status == "RECOVERING"
    assert second.project_id == "project.two"
    assert second.status == "IDLE"
    assert third.project_id == "project.one"
    assert third.status == "RECOVERING"
    assert fourth.project_id == "project.two"
    assert fourth.status == "VISITED"
    assert runner_a.run_calls == []
    assert runner_b.run_calls


async def test_page_buffers_are_retained_and_next_page_uses_cursor() -> None:
    first = stored_task("task.01")
    second = stored_task("task.02")
    third = stored_task("task.03")
    cursor = cursor_for(second)
    store = FakeTaskStore(
        {
            None: page((first, second), next_cursor=cursor),
            cursor: page((third,)),
        }
    )
    runner = FakeRunner()
    scheduler = make_scheduler(store, runner, page_size=2)

    turns = [await scheduler.run_one(NOW) for _ in range(5)]

    assert [call[1] for call in store.calls] == [None, cursor]
    assert [turn.task_key.task_id for turn in turns if turn.task_key is not None] == [
        "task.01",
        "task.02",
        "task.03",
    ]
    assert all(call[2] == 2 for call in store.calls)


async def test_page_failure_does_not_advance_cursor_and_other_lane_gets_a_turn() -> None:
    first = stored_task("task.01")
    second = stored_task("task.02")
    cursor = cursor_for(second)
    store = FakeTaskStore(
        {
            None: page((first, second), next_cursor=cursor),
            cursor: RuntimeError("database secret detail"),
        }
    )
    runner = FakeRunner()
    scheduler = make_scheduler(store, runner, page_size=2)

    await scheduler.run_one(NOW)
    await scheduler.run_one(NOW)
    await scheduler.run_one(NOW)
    await scheduler.run_one(NOW)
    before = len(runner.run_calls)
    with pytest.raises(ProductSchedulerPageError) as error:
        await scheduler.run_one(NOW)
    assert "database secret detail" not in str(error.value)
    assert (await scheduler.run_one(NOW)).lane == "QUOTA_WAIT"
    with pytest.raises(ProductSchedulerPageError) as retry_error:
        await scheduler.run_one(NOW)
    assert retry_error.value.project_id == "project.one"
    assert retry_error.value.lane == "RUNNABLE"

    assert [call[1] for call in store.calls] == [None, cursor, cursor]
    assert len(runner.run_calls) == before


async def test_oversized_or_duplicate_due_pages_fail_before_any_visit() -> None:
    oversized_store = FakeTaskStore({None: page((stored_task("task.01"), stored_task("task.02")))})
    task_scheduler = make_scheduler(oversized_store, FakeRunner(), page_size=1)
    with pytest.raises(ProductSchedulerPageError):
        await task_scheduler.run_one(NOW)

    oversized_runner = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(
                    TaskKey(project_id="project.one", task_id="task.q1"),
                    TaskKey(project_id="project.one", task_id="task.q2"),
                ),
                next_cursor=None,
            )
        }
    )
    oversized_scheduler = make_scheduler(
        FakeTaskStore({None: page(())}), oversized_runner, page_size=1
    )
    await oversized_scheduler.run_one(NOW)
    with pytest.raises(ProductSchedulerPageError):
        await oversized_scheduler.run_one(NOW)

    duplicate_key = TaskKey(project_id="project.one", task_id="task.same")
    duplicate_runner = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(duplicate_key, duplicate_key),
                next_cursor=None,
            )
        }
    )
    duplicate_scheduler = make_scheduler(FakeTaskStore({None: page(())}), duplicate_runner)
    await duplicate_scheduler.run_one(NOW)
    with pytest.raises(ProductSchedulerPageError):
        await duplicate_scheduler.run_one(NOW)
    assert oversized_runner.due_visit_calls == []
    assert duplicate_runner.due_visit_calls == []


async def test_new_scheduler_starts_discovery_at_first_page() -> None:
    first = stored_task("task.01")
    cursor = cursor_for(first)
    store = FakeTaskStore(
        {
            None: page((first,), next_cursor=cursor),
            cursor: page(()),
        }
    )
    runner = FakeRunner()
    old = make_scheduler(store, runner)
    await old.run_one(NOW)
    new = make_scheduler(store, runner)

    await new.run_one(NOW)

    assert store.calls[0][1] is None
    assert store.calls[1][1] is None


async def test_recovery_must_be_ready_before_any_forward_progress() -> None:
    record = stored_task("task.01")
    store = FakeTaskStore({None: page((record,))})
    runner = FakeRunner(recover_status="RECOVERING")
    scheduler = make_scheduler(store, runner)

    turn = await scheduler.run_one(NOW)

    assert turn.status == "RECOVERING"
    assert runner.recover_calls == [TaskKey(project_id="project.one", task_id="task.01")]
    assert runner.run_calls == []
    assert runner.due_visit_calls == []


async def test_due_visit_receives_cancellation_and_discovery_never_probes_quota() -> None:
    runner = FakeRunner(
        {
            None: QuotaWaitPage(
                task_keys=(TaskKey(project_id="project.one", task_id="task.q"),),
                next_cursor=None,
            )
        }
    )
    store = FakeTaskStore({None: page(())})
    scheduler = make_scheduler(store, runner)
    cancellation = asyncio.Event()

    await scheduler.run_one(NOW)
    turn = await scheduler.run_one(NOW, cancellation=cancellation)

    assert turn.lane == "QUOTA_WAIT"
    assert runner.due_visit_calls == [
        (TaskKey(project_id="project.one", task_id="task.q"), cancellation)
    ]
    assert runner.observer_calls == 0


async def test_product_runner_due_visit_carries_cancellation_to_locked_run() -> None:
    from agent_harness.core.product_runner import ProductRunner

    key = TaskKey(project_id="project.one", task_id="task.quota")
    head = stored_task("task.quota", state="WAITING_FOR_QUOTA")
    seen: list[asyncio.Event | None] = []

    class TaskPort:
        def get_task(self, requested: TaskKey) -> StoredTaskRecord | None:
            assert requested == key
            return head

    class WaitPort:
        def get(self, project_id: str, task_id: str) -> None:
            assert (project_id, task_id) == (key.project_id, key.task_id)
            return None

    runner: Any = cast(Any, object.__new__(ProductRunner))
    runner._project_id = key.project_id
    runner._role_id = "role.dev"
    runner._tasks = TaskPort()
    runner._waits = WaitPort()

    class RetryPort:
        def get(self, project_id: str, task_id: str) -> None:
            assert (project_id, task_id) == (key.project_id, key.task_id)
            return None

    runner._observation_retries = RetryPort()
    runner._process_use_gate = None
    runner._process_use_generation = None
    runner._now = lambda: NOW
    runner._lock = lambda requested: nullcontext()

    async def locked_run(
        requested: TaskKey,
        cancellation: asyncio.Event | None,
        process_use_lease: Any,
    ) -> RunnerOutcome:
        assert requested == key
        assert process_use_lease is None
        seen.append(cancellation)
        return RunnerOutcome(status="WAITING_FOR_QUOTA", task_state="WAITING_FOR_QUOTA")

    runner._run_locked = locked_run
    cancellation = asyncio.Event()

    assert runner.project_id == key.project_id
    assert runner.role_id == "role.dev"

    await runner.visit_due_quota_wait(key, cancellation=cancellation)

    assert seen == [cancellation]


async def test_owner_gate_fails_closed_before_discovery_and_after_recovery() -> None:
    record = stored_task("task.01")
    store = FakeTaskStore({None: page((record,))})
    runner = FakeRunner()
    scheduler = make_scheduler(store, runner, active=lambda: False)

    turn = await scheduler.run_one(NOW)

    assert turn.status == "FENCED"
    assert store.calls == []
    assert runner.recover_calls == []


async def test_owner_gate_is_rechecked_before_forward_progress() -> None:
    record = stored_task("task.01")
    store = FakeTaskStore({None: page((record,))})
    runner = FakeRunner()
    checks = 0

    def gate() -> bool:
        nonlocal checks
        checks += 1
        return checks < 3

    scheduler = make_scheduler(store, runner, active=gate)
    turn = await scheduler.run_one(NOW)

    assert turn.status == "FENCED"
    assert len(runner.recover_calls) == 1
    assert runner.run_calls == []


async def test_owner_gate_is_rechecked_before_recovery() -> None:
    record = stored_task("task.01")
    store = FakeTaskStore({None: page((record,))})
    runner = FakeRunner()
    checks = 0

    def gate() -> bool:
        nonlocal checks
        checks += 1
        return checks == 1

    scheduler = make_scheduler(store, runner, active=gate)
    turn = await scheduler.run_one(NOW)

    assert turn.status == "FENCED"
    assert store.calls == [("project.one", None, 2)]
    assert runner.recover_calls == []
    assert runner.run_calls == []


async def test_concurrent_turns_serialize_task_visits() -> None:
    record = stored_task("task.01")
    store = FakeTaskStore({None: page((record,))})
    runner = FakeRunner()
    scheduler = make_scheduler(store, runner)

    await asyncio.gather(scheduler.run_one(NOW), scheduler.run_one(NOW))

    assert len(runner.run_calls) == 1
    assert len(runner.due_visit_calls) <= 1
