"""Bounded, in-memory discovery and single-Task visits for Product Runtime."""

from __future__ import annotations

import asyncio
import inspect
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.core.product_runner_types import RecoveryOutcome, RunnerOutcome
from agent_harness.core.product_runner_waits import QuotaWaitPage
from agent_harness.state import TaskKey, TaskPage, TaskPageCursor, TaskStore
from agent_harness.state.tasks import TaskHeadPage, TaskHeadSummary

_PROJECT_ID = TypeAdapter(OpaqueId)
_MAX_PROJECTS = 16
_MAX_PAGE_SIZE = 128
OwnerStateGate = Callable[[], bool | Awaitable[bool]]
TaskVisit = Callable[[asyncio.Event | None], Awaitable[RunnerOutcome | None]]
OwnerTaskVisit = Callable[
    [TaskKey, TaskVisit, asyncio.Event | None], Awaitable[RunnerOutcome | None]
]


class ProductSchedulerError(Exception):
    """Base error for the offline Product scheduler component."""


class ProductSchedulerInvalidInput(ProductSchedulerError):
    """An explicit Project binding or scheduler setting is invalid."""


class ProductSchedulerPageError(ProductSchedulerError):
    """A bounded page could not be read or validated; the cursor remains unchanged."""

    def __init__(self, project_id: str, lane: str, cause_type: str) -> None:
        super().__init__(f"{lane} discovery failed for Project {project_id} ({cause_type[:64]})")
        self.project_id = project_id
        self.lane = lane
        self.cause_type = cause_type[:64]


class ProductRunnerPort(Protocol):
    """Only the recovery, discovery, and visit calls used by the scheduler."""

    @property
    def project_id(self) -> str: ...

    @property
    def role_id(self) -> str: ...

    async def recover(self, key: TaskKey) -> RecoveryOutcome: ...

    async def run(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome: ...

    async def due_quota_waits(
        self,
        now: datetime,
        *,
        after: TaskPageCursor | None = None,
        page_size: int = 128,
    ) -> QuotaWaitPage: ...

    async def visit_due_quota_wait(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome | None: ...


@dataclass(frozen=True)
class ProductProjectBinding:
    """Explicit per-Project discovery and runner resources."""

    project_id: str
    role_id: str
    task_store: TaskStore
    runner: ProductRunnerPort

    def __post_init__(self) -> None:
        try:
            _PROJECT_ID.validate_python(self.project_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductSchedulerInvalidInput("project_id is invalid") from error
        try:
            _PROJECT_ID.validate_python(self.role_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductSchedulerInvalidInput("role_id is invalid") from error
        if self.task_store is None or self.runner is None:
            raise ProductSchedulerInvalidInput("TaskStore and runner are required")
        try:
            runner_project_id = _PROJECT_ID.validate_python(self.runner.project_id)
            runner_role_id = _PROJECT_ID.validate_python(self.runner.role_id)
        except (AttributeError, ValidationError, ValueError, TypeError) as error:
            raise ProductSchedulerInvalidInput("runner identity is invalid") from error
        if runner_project_id != self.project_id:
            raise ProductSchedulerInvalidInput("runner Project does not match its binding")
        if runner_role_id != self.role_id:
            raise ProductSchedulerInvalidInput("runner Role does not match its binding")
        if not callable(getattr(self.task_store, "list_project_tasks", None)):
            raise ProductSchedulerInvalidInput("TaskStore must support bounded Project pages")
        for name in ("recover", "run", "due_quota_waits", "visit_due_quota_wait"):
            if not callable(getattr(self.runner, name, None)):
                raise ProductSchedulerInvalidInput(
                    "runner is missing a required ProductRunner call"
                )


@dataclass(frozen=True)
class ProductSchedulerTurn:
    """One bounded scheduler result; no cursor or candidate is durable."""

    status: Literal["IDLE", "RECOVERING", "VISITED", "STOPPED", "FENCED"]
    project_id: str | None = None
    lane: Literal["RUNNABLE", "QUOTA_WAIT"] | None = None
    task_key: TaskKey | None = None
    recovery: RecoveryOutcome | None = None
    outcome: RunnerOutcome | None = None


@dataclass
class _LaneState:
    cursor: TaskPageCursor | None = None
    candidates: deque[TaskKey] = field(default_factory=deque)
    last_page: bool = False


@dataclass
class _ProjectState:
    binding: ProductProjectBinding
    runnable: _LaneState = field(default_factory=_LaneState)
    quota_wait: _LaneState = field(default_factory=_LaneState)


class ProductRuntimeScheduler:
    """Fair bounded scheduler over explicitly supplied PRODUCT Project bindings.

    One call to ``run_one`` reads at most one page from one lane/Project pair and can visit
    at most one Task. Discovery itself never invokes the quota observer or a provider.
    """

    def __init__(
        self,
        bindings: Sequence[ProductProjectBinding],
        *,
        owner_is_active: OwnerStateGate,
        page_size: int = 32,
    ) -> None:
        if isinstance(bindings, (str, bytes)) or not isinstance(bindings, Sequence):
            raise ProductSchedulerInvalidInput("bindings must be a nonempty sequence")
        if not 1 <= len(bindings) <= _MAX_PROJECTS:
            raise ProductSchedulerInvalidInput(
                f"bindings must contain 1 through {_MAX_PROJECTS} Projects"
            )
        if type(page_size) is not int or not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise ProductSchedulerInvalidInput(
                f"page_size must be an integer from 1 through {_MAX_PAGE_SIZE}"
            )
        if not callable(owner_is_active):
            raise ProductSchedulerInvalidInput("owner_is_active must be callable")
        copied = tuple(bindings)
        if not all(isinstance(binding, ProductProjectBinding) for binding in copied):
            raise ProductSchedulerInvalidInput("every binding must be a ProductProjectBinding")
        project_ids = tuple(binding.project_id for binding in copied)
        if len(set(project_ids)) != len(project_ids):
            raise ProductSchedulerInvalidInput("Project bindings must be unique")
        self._projects = tuple(_ProjectState(binding) for binding in copied)
        self._owner_is_active = owner_is_active
        self._page_size = page_size
        self._project_count = len(self._projects)
        self._cycle_size = self._project_count * 2
        self._next_turn = 0
        self._turn_lock = asyncio.Lock()

    async def run_one(
        self,
        now: datetime,
        *,
        cancellation: asyncio.Event | None = None,
        owner_task_visit: OwnerTaskVisit | None = None,
    ) -> ProductSchedulerTurn:
        """Run one fair discovery turn and, when safe, one Task visit.

        Store page errors are propagated. The slot advances before IO, while that lane's cursor
        and buffered candidates change only after a successful, validated page response.
        """
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ProductSchedulerInvalidInput("now must be an aware datetime")
        if cancellation is not None and not isinstance(cancellation, asyncio.Event):
            raise ProductSchedulerInvalidInput("cancellation must be an asyncio.Event or None")
        if cancellation is not None and cancellation.is_set():
            return ProductSchedulerTurn(status="STOPPED")

        async with self._turn_lock:
            if cancellation is not None and cancellation.is_set():
                return ProductSchedulerTurn(status="STOPPED")
            if not await self._owner_active():
                return ProductSchedulerTurn(status="FENCED")
            turn = self._next_turn
            self._next_turn = (turn + 1) % self._cycle_size
            project_index = turn % self._project_count
            lane_name = (project_index + turn // self._project_count) % 2
            project = self._projects[project_index]
            lane: Literal["RUNNABLE", "QUOTA_WAIT"] = "RUNNABLE" if lane_name == 0 else "QUOTA_WAIT"
            state = project.runnable if lane == "RUNNABLE" else project.quota_wait
            binding = project.binding

            if state.candidates:
                key = state.candidates.popleft()
            else:
                if state.last_page:
                    state.cursor = None
                    state.last_page = False
                try:
                    candidates, next_cursor = await self._read_page(
                        project, lane, state.cursor, now
                    )
                except Exception as error:
                    raise ProductSchedulerPageError(
                        binding.project_id, lane, type(error).__name__
                    ) from None
                state.cursor = next_cursor
                state.last_page = next_cursor is None
                state.candidates.extend(candidates)
                if not state.candidates:
                    return ProductSchedulerTurn(
                        status="IDLE", project_id=binding.project_id, lane=lane
                    )
                key = state.candidates.popleft()

            if cancellation is not None and cancellation.is_set():
                state.candidates.appendleft(key)
                return ProductSchedulerTurn(
                    status="STOPPED", project_id=binding.project_id, lane=lane
                )
            if not await self._owner_active():
                state.candidates.appendleft(key)
                return ProductSchedulerTurn(
                    status="FENCED", project_id=binding.project_id, lane=lane
                )

            recovery = await binding.runner.recover(key)
            if recovery.status != "READY":
                return ProductSchedulerTurn(
                    status="RECOVERING",
                    project_id=binding.project_id,
                    lane=lane,
                    task_key=key,
                    recovery=recovery,
                )
            if cancellation is not None and cancellation.is_set():
                state.candidates.appendleft(key)
                return ProductSchedulerTurn(
                    status="STOPPED",
                    project_id=binding.project_id,
                    lane=lane,
                    task_key=key,
                    recovery=recovery,
                )
            if not await self._owner_active():
                state.candidates.appendleft(key)
                return ProductSchedulerTurn(
                    status="FENCED",
                    project_id=binding.project_id,
                    lane=lane,
                    task_key=key,
                    recovery=recovery,
                )

            async def visit(cancellation_event: asyncio.Event | None) -> RunnerOutcome | None:
                if lane == "RUNNABLE":
                    return await binding.runner.run(key, cancellation=cancellation_event)
                return await binding.runner.visit_due_quota_wait(
                    key, cancellation=cancellation_event
                )

            outcome = (
                await visit(cancellation)
                if owner_task_visit is None
                else await owner_task_visit(key, visit, cancellation)
            )
            return ProductSchedulerTurn(
                status="VISITED",
                project_id=binding.project_id,
                lane=lane,
                task_key=key,
                recovery=recovery,
                outcome=outcome,
            )

    async def _owner_active(self) -> bool:
        """Fail closed when the current durable owner state cannot be confirmed active."""
        try:
            result = self._owner_is_active()
            if inspect.isawaitable(result):
                result = await result
            return result is True
        except Exception:
            return False

    async def _read_page(
        self,
        project: _ProjectState,
        lane: Literal["RUNNABLE", "QUOTA_WAIT"],
        cursor: TaskPageCursor | None,
        now: datetime,
    ) -> tuple[tuple[TaskKey, ...], TaskPageCursor | None]:
        binding = project.binding
        if lane == "QUOTA_WAIT":
            due_page = await binding.runner.due_quota_waits(
                now, after=cursor, page_size=self._page_size
            )
            if not isinstance(due_page, QuotaWaitPage):
                raise ProductSchedulerError("runner returned an invalid quota-wait page")
            if len(due_page.task_keys) > self._page_size:
                raise ProductSchedulerError("runner returned an oversized quota-wait page")
            if due_page.next_cursor is not None and not isinstance(
                due_page.next_cursor, TaskPageCursor
            ):
                raise ProductSchedulerError("runner returned an invalid quota-wait cursor")
            if (
                due_page.next_cursor is not None
                and due_page.next_cursor.project_id != binding.project_id
            ):
                raise ProductSchedulerError("runner returned a cursor for another Project")
            if len(set(due_page.task_keys)) != len(due_page.task_keys):
                raise ProductSchedulerError("runner returned duplicate quota-wait Tasks")
            for key in due_page.task_keys:
                if not isinstance(key, TaskKey) or key.project_id != binding.project_id:
                    raise ProductSchedulerError("runner returned a Task from another Project")
            return due_page.task_keys, due_page.next_cursor

        task_store = binding.task_store
        list_page = getattr(task_store, "list_project_task_heads", None)
        page_type: type[TaskHeadPage] | type[TaskPage]
        if callable(list_page):
            page_type = TaskHeadPage
        else:
            list_page = task_store.list_project_tasks
            page_type = TaskPage
        task_page = await _call_task_store_page(
            list_page,
            binding.project_id,
            after=cursor,
            page_size=self._page_size,
        )
        if not isinstance(task_page, page_type):
            raise ProductSchedulerError("TaskStore returned an invalid page")
        if len(task_page.items) > self._page_size:
            raise ProductSchedulerError("TaskStore returned an oversized page")
        keys: list[TaskKey] = []
        for item in task_page.items:
            key = item.key
            if key.project_id != binding.project_id:
                raise ProductSchedulerError("TaskStore returned a Task from another Project")
            task = item if isinstance(item, TaskHeadSummary) else item.task
            if task.runner_kind == "PRODUCT" and task.state in ("RUNNING", "RECOVERING"):
                keys.append(key)
        if (
            task_page.next_cursor is not None
            and task_page.next_cursor.project_id != binding.project_id
        ):
            raise ProductSchedulerError("TaskStore returned a cursor for another Project")
        return tuple(keys), task_page.next_cursor


async def _call_task_store_page(
    list_page: Callable[..., TaskHeadPage | TaskPage],
    project_id: str,
    *,
    after: TaskPageCursor | None,
    page_size: int,
) -> TaskHeadPage | TaskPage:
    """Run a synchronous store page read without abandoning its thread on cancellation."""
    pending = asyncio.create_task(
        asyncio.to_thread(
            list_page,
            project_id,
            after=after,
            page_size=page_size,
        )
    )
    cancelled = False
    while not pending.done():
        try:
            await asyncio.shield(pending)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return pending.result()


__all__ = [
    "ProductProjectBinding",
    "ProductRunnerPort",
    "ProductRuntimeScheduler",
    "ProductSchedulerError",
    "ProductSchedulerInvalidInput",
    "ProductSchedulerPageError",
    "ProductSchedulerTurn",
    "OwnerStateGate",
]
