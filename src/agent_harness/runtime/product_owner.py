"""Fake-only in-process Product Runtime owner loop and STOP drain coordinator."""

from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from agent_harness.core.product_runner_types import RunnerBusy
from agent_harness.runtime.local import read_current_process_identity
from agent_harness.runtime.product_generation import ProductRuntimeGeneration
from agent_harness.runtime.product_scheduler import (
    ProductRuntimeScheduler,
    ProductSchedulerTurn,
)
from agent_harness.runtime.product_submission_reconciliation import (
    ProductSubmissionReconciler,
    ProductSubmissionReconciliationError,
    ProductSubmissionReconciliationOutcome,
    ProductSubmissionRunnerPort,
)
from agent_harness.runtime.product_task_cancellation_reconciliation import (
    ProductTaskCancellationDeliveryOutcome,
    ProductTaskCancellationReconciler,
    ProductTaskCancellationRunnerPort,
)
from agent_harness.runtime.product_task_resume_reconciliation import (
    ProductTaskResumeDeliveryOutcome,
    ProductTaskResumeReconciler,
    ProductTaskResumeRunnerPort,
)
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.product_task_cancellations import (
    ProductTaskCancellationPage,
    StoredProductTaskCancellation,
)
from agent_harness.state.runtime_control import (
    ConfirmStop,
    RuntimeControlCommandCursor,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.tasks import TaskKey

_COMMAND_PAGE_SIZE = 64
_MAX_PAGES_PER_POLL = 4
_MAX_CAS_ATTEMPTS = 3
_MAX_POLL_INTERVAL = 30.0
_MAX_DRAIN_TIMEOUT = 300.0
_MAX_BUSY_RETRIES = 5
_MAX_BUSY_BACKOFF = 8.0

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProductRuntimeOwnerResult:
    """Truthful outcome of the in-process generation owner loop."""

    status: Literal["STOPPED", "UNKNOWN"]
    stop_command_id: str | None = None
    reason: str | None = None


class ProductRuntimeOwnerLoopError(Exception):
    """The Product Runtime owner loop cannot continue safely."""


class _SubmissionStoreBusy(Exception):
    """A submission reconciliation turn was aborted only because a store was busy."""


def _has_storage_unavailable_cause(error: BaseException) -> bool:
    """Follow explicit `raise ... from` links only; implicit context never qualifies."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if isinstance(current, StorageUnavailable):
            return True
        seen.add(id(current))
        current = current.__cause__
    return False


class ProductRuntimeOwnerLoop:
    """Poll one ready generation, dispatch bounded visits, and drain a matching STOP."""

    def __init__(
        self,
        generation: ProductRuntimeGeneration,
        *,
        poll_interval_seconds: float = 0.25,
        drain_timeout_seconds: float = 30.0,
    ) -> None:
        if not isinstance(generation, ProductRuntimeGeneration):
            raise ProductRuntimeOwnerLoopError("a ready Product Runtime generation is required")
        if (
            isinstance(poll_interval_seconds, bool)
            or not isinstance(poll_interval_seconds, (int, float))
            or not math.isfinite(poll_interval_seconds)
            or not 0.01 <= poll_interval_seconds <= _MAX_POLL_INTERVAL
        ):
            raise ProductRuntimeOwnerLoopError("poll interval is outside the supported bound")
        if (
            isinstance(drain_timeout_seconds, bool)
            or not isinstance(drain_timeout_seconds, (int, float))
            or not math.isfinite(drain_timeout_seconds)
            or not 0.01 <= drain_timeout_seconds <= _MAX_DRAIN_TIMEOUT
        ):
            raise ProductRuntimeOwnerLoopError("drain timeout is outside the supported bound")
        self._generation = generation
        self._poll_interval = float(poll_interval_seconds)
        self._drain_timeout = float(drain_timeout_seconds)
        self._cursor: RuntimeControlCommandCursor | None = None
        self._scheduler = ProductRuntimeScheduler(
            generation.bindings,
            owner_is_active=lambda: generation._generation_is_active(generation.generation),
        )
        self._submission_reconcilers = self._make_submission_reconcilers()
        self._next_submission_project = 0
        self._resume_reconcilers = self._make_resume_reconcilers()
        self._next_resume_project = 0
        self._cancellation_reconcilers = self._make_cancellation_reconcilers()
        self._next_cancellation_project = 0
        self._cancellation_sweep_complete: set[int] = set()
        self._prefer_resume_queue = False
        self._pending_tasks: set[asyncio.Task[Any]] = set()

    def _make_submission_reconcilers(self) -> tuple[ProductSubmissionReconciler, ...]:
        resources = self._generation.resources
        reconcilers: list[ProductSubmissionReconciler] = []
        for binding in self._generation.bindings:
            project = resources.configuration.get_latest_project(binding.project_id)
            if project is None:
                raise ProductRuntimeOwnerLoopError(
                    "submission reconciliation Project configuration is unavailable"
                )
            try:
                reconcilers.append(
                    ProductSubmissionReconciler(
                        project=project,
                        submission_store=resources.submissions,
                        runner=cast(ProductSubmissionRunnerPort, binding.runner),
                        task_store=binding.task_store,
                        execution_store=resources.execution,
                        process_use_gate=self._generation.process_use_gate,
                        generation=self._generation.generation,
                    )
                )
            except Exception as error:
                raise ProductRuntimeOwnerLoopError(
                    "submission reconciliation binding is invalid"
                ) from error
        if not reconcilers:
            raise ProductRuntimeOwnerLoopError("submission reconciliation Projects are missing")
        return tuple(reconcilers)

    def _make_resume_reconcilers(self) -> tuple[ProductTaskResumeReconciler, ...]:
        resources = self._generation.resources
        runtime_id = self._generation.owner_identity.runtime_id
        owner_generation = self._generation.owner_identity.generation
        reconcilers: list[ProductTaskResumeReconciler] = []
        for binding in self._generation.bindings:
            try:
                reconcilers.append(
                    ProductTaskResumeReconciler(
                        project_id=binding.project_id,
                        resume_store=resources.task_resumes,
                        runner=cast(
                            ProductTaskResumeRunnerPort,
                            _MonitoredProductTaskResumeRunner(
                                self, cast(ProductTaskResumeRunnerPort, binding.runner)
                            ),
                        ),
                        runtime_id=runtime_id,
                        owner_generation=owner_generation,
                    )
                )
            except Exception as error:
                raise ProductRuntimeOwnerLoopError(
                    "Task resume reconciliation binding is invalid"
                ) from error
        if not reconcilers:
            raise ProductRuntimeOwnerLoopError("Task resume reconciliation Projects are missing")
        return tuple(reconcilers)

    def _make_cancellation_reconcilers(self) -> tuple[ProductTaskCancellationReconciler, ...]:
        resources = self._generation.resources
        owner_generation = self._generation.owner_identity.generation
        reconcilers: list[ProductTaskCancellationReconciler] = []
        for binding in self._generation.bindings:
            try:
                reconcilers.append(
                    ProductTaskCancellationReconciler(
                        project_id=binding.project_id,
                        cancellation_store=resources.task_cancellations,
                        runner=cast(ProductTaskCancellationRunnerPort, binding.runner),
                        owner_generation=owner_generation,
                    )
                )
            except Exception as error:
                raise ProductRuntimeOwnerLoopError(
                    "Task cancellation reconciliation binding is invalid"
                ) from error
        if not reconcilers:
            raise ProductRuntimeOwnerLoopError(
                "Task cancellation reconciliation Projects are missing"
            )
        return tuple(reconcilers)

    async def _run_owner_turn(
        self,
    ) -> (
        ProductSchedulerTurn
        | ProductSubmissionReconciliationOutcome
        | ProductTaskResumeDeliveryOutcome
        | ProductTaskCancellationDeliveryOutcome
    ):
        """Check durable request queues fairly before one scheduler discovery/visit."""
        if not await self._generation._generation_is_active(self._generation.generation):
            return ProductSchedulerTurn(status="FENCED")
        cancellation_outcome = await self._reconcile_cancellation_queue()
        if cancellation_outcome is not None:
            return cancellation_outcome
        queue_order = (
            ("resume", "submission")
            if self._prefer_resume_queue
            else (
                "submission",
                "resume",
            )
        )
        self._prefer_resume_queue = not self._prefer_resume_queue
        for queue_kind in queue_order:
            if queue_kind == "submission":
                submission_outcome = await self._reconcile_submission_queue()
                if submission_outcome is not None:
                    return submission_outcome
            else:
                resume_outcome = await self._reconcile_resume_queue()
                if resume_outcome is not None:
                    return resume_outcome
        try:
            return await self._scheduler.run_one(
                datetime.now(UTC),
                cancellation=self._generation.cancellation,
                owner_task_visit=self._run_task_visit_with_cancellation,
            )
        except RunnerBusy:
            return ProductSchedulerTurn(status="IDLE")

    async def _reconcile_cancellation_queue(
        self,
    ) -> ProductTaskCancellationDeliveryOutcome | ProductSchedulerTurn | None:
        count = len(self._cancellation_reconcilers)
        start = self._next_cancellation_project
        self._next_cancellation_project = (start + 1) % count
        scanning = False
        for offset in range(count):
            index = (start + offset) % count
            if index in self._cancellation_sweep_complete:
                continue
            outcome = await self._cancellation_reconcilers[index].reconcile_one()
            if outcome.status == "IDLE":
                self._cancellation_sweep_complete.add(index)
                continue
            if outcome.status == "SCANNING":
                scanning = True
                continue
            if outcome.status == "DEFERRED":
                return ProductSchedulerTurn(status="FENCED")
            if outcome.status in {"CLOSED", "RECOVERY_PARKED"}:
                return outcome
            raise ProductRuntimeOwnerLoopError("Task cancellation outcome is invalid")
        if len(self._cancellation_sweep_complete) == count:
            self._cancellation_sweep_complete.clear()
            return None
        if scanning or self._cancellation_sweep_complete:
            return ProductTaskCancellationDeliveryOutcome(status="SCANNING")
        return None

    async def _run_task_visit_with_cancellation[T](
        self,
        key: TaskKey,
        visit: Callable[[asyncio.Event | None], Awaitable[T]],
        stop_event: asyncio.Event | None,
        *,
        after_task_cancellation: Callable[[], Awaitable[T | None]] | None = None,
    ) -> T:
        """Monitor one exact active Task and drain it before applying its retained intent."""
        generation = self._generation
        cancellation_store = generation.resources.task_cancellations
        runner = cast(ProductTaskCancellationRunnerPort, self._runner_for(key.project_id))
        task_cancel_event = asyncio.Event()
        combined_event = asyncio.Event()
        if stop_event is not None and stop_event.is_set():
            combined_event.set()
            return await visit(combined_event)

        async def monitor() -> StoredProductTaskCancellation | None:
            while True:
                if stop_event is not None and stop_event.is_set():
                    combined_event.set()
                    return None
                page = cancellation_store.list_for_task(key.project_id, key.task_id, limit=64)
                if (
                    type(page) is not ProductTaskCancellationPage
                    or page.project_id != key.project_id
                    or page.task_id != key.task_id
                ):
                    raise ProductRuntimeOwnerLoopError("active Task cancellation page is invalid")
                if page.requests:
                    task_cancel_event.set()
                    combined_event.set()
                    return page.requests[0]
                await asyncio.sleep(0.1)

        async def run_visit() -> T:
            return await visit(combined_event)

        visit_task: asyncio.Task[T] = asyncio.create_task(run_visit())
        monitor_task: asyncio.Task[StoredProductTaskCancellation | None] = asyncio.create_task(
            monitor()
        )
        done, _pending = await asyncio.wait(
            {visit_task, monitor_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if monitor_task in done:
            try:
                request = monitor_task.result()
            except Exception as error:
                combined_event.set()
                try:
                    await visit_task
                except Exception:
                    pass
                raise ProductRuntimeOwnerLoopError(
                    "active Task cancellation monitor failed"
                ) from error
            if request is None:
                combined_event.set()
                return await visit_task
            if not task_cancel_event.is_set():
                raise ProductRuntimeOwnerLoopError(
                    "active Task cancellation cause was not retained"
                )
            outcome = await visit_task
            if stop_event is not None and stop_event.is_set():
                return outcome
            result = await runner.cancel_task(
                request,
                key,
                cancellation_store,
                owner_generation=generation.owner_identity.generation,
            )
            if result.status not in {"DEFERRED", "UNCHANGED", "CLOSED", "RECOVERY_PARKED"}:
                raise ProductRuntimeOwnerLoopError(
                    "ProductRunner returned an invalid cancellation result"
                )
            if (
                after_task_cancellation is not None
                and result.status in {"CLOSED", "UNCHANGED"}
                and result.task_state in {"COMPLETED", "FAILED", "CANCELLED"}
            ):
                settled = await after_task_cancellation()
                if settled is not None:
                    return settled
            return outcome

        try:
            return visit_task.result()
        finally:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass

    def _runner_for(self, project_id: str) -> object:
        binding = next(
            (item for item in self._generation.bindings if item.project_id == project_id), None
        )
        if binding is None:
            raise ProductRuntimeOwnerLoopError("active Task Project binding is missing")
        return binding.runner

    async def _reconcile_submission_queue(
        self,
    ) -> ProductSubmissionReconciliationOutcome | ProductSchedulerTurn | None:
        count = len(self._submission_reconcilers)
        start = self._next_submission_project
        self._next_submission_project = (start + 1) % count
        for offset in range(count):
            try:
                outcome = await self._submission_reconcilers[
                    (start + offset) % count
                ].reconcile_one()
            except ProductSubmissionReconciliationError as error:
                # Every phase is idempotent against the stores and the request stays QUEUED
                # (crash-restart equivalence, see PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md), so a
                # busy or unavailable store is retried on a later visit instead of failing closed.
                if _has_storage_unavailable_cause(error):
                    raise _SubmissionStoreBusy(error.phase) from error
                raise
            if outcome.status == "RECONCILED":
                return outcome
            if outcome.status == "DEFERRED":
                return ProductSchedulerTurn(status="FENCED")
            if outcome.status != "IDLE":
                raise ProductRuntimeOwnerLoopError("submission reconciliation outcome is invalid")
        return None

    async def _reconcile_resume_queue(
        self,
    ) -> ProductTaskResumeDeliveryOutcome | ProductSchedulerTurn | None:
        count = len(self._resume_reconcilers)
        start = self._next_resume_project
        self._next_resume_project = (start + 1) % count
        for offset in range(count):
            outcome = await self._resume_reconcilers[(start + offset) % count].deliver_one()
            if outcome.status == "IDLE":
                continue
            if outcome.status == "DEFERRED":
                return ProductSchedulerTurn(status="FENCED")
            if outcome.status in {"SCANNING", "DELIVERED", "RECOVERY_PARKED", "RECONCILED"}:
                return outcome
            raise ProductRuntimeOwnerLoopError("Task resume reconciliation outcome is invalid")
        return None

    async def run_until_stopped(self) -> ProductRuntimeOwnerResult:
        """Run at most one scheduler visit at a time until STOP or uncertainty."""
        if not self._generation._claim_owner_loop():
            raise ProductRuntimeOwnerLoopError("generation already has an owner loop")
        active: asyncio.Task[object] | None = None
        next_visit_at = 0.0
        busy_failures = 0
        try:
            while True:
                stop_id, caught_up = self._scan_commands()
                if stop_id is not None:
                    return await self._stop_and_drain(stop_id, active)

                if active is not None and active.done():
                    try:
                        turn = active.result()
                    except _SubmissionStoreBusy as busy:
                        busy_failures += 1
                        _LOG.warning(
                            "Product owner submission reconciliation hit a busy store "
                            "(phase %s, consecutive failure %d of %d)",
                            busy.args[0],
                            busy_failures,
                            _MAX_BUSY_RETRIES,
                        )
                        if busy_failures >= _MAX_BUSY_RETRIES:
                            return await self._uncertain(
                                "owner loop control or scheduler state is uncertain"
                            )
                        active = None
                        next_visit_at = time.monotonic() + min(
                            _MAX_BUSY_BACKOFF, self._poll_interval * 2**busy_failures
                        )
                        continue
                    except Exception:
                        return await self._uncertain(
                            "owner loop control or scheduler state is uncertain"
                        )
                    active = None
                    busy_failures = 0
                    if getattr(turn, "status", None) in ("FENCED", "STOPPED"):
                        return await self._uncertain(
                            "owner loop control or scheduler state is uncertain"
                        )
                    next_visit_at = time.monotonic() + self._poll_interval

                if caught_up and active is None:
                    delay = next_visit_at - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(min(delay, self._poll_interval))
                        continue
                    active = asyncio.create_task(self._run_owner_turn())
                    self._pending_tasks.add(active)
                    active.add_done_callback(self._pending_tasks.discard)

                if active is None:
                    await asyncio.sleep(self._poll_interval)
                    continue
                await asyncio.wait({active}, timeout=self._poll_interval)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None:
                current.uncancel()
            await self._uncertain("owner loop control or scheduler state is uncertain")
            raise
        except Exception:
            return await self._uncertain("owner loop control or scheduler state is uncertain")

    def _scan_commands(self) -> tuple[str | None, bool]:
        """Read a bounded command-history slice and return a matching pending STOP."""
        for _page_number in range(_MAX_PAGES_PER_POLL):
            page = self._generation.resources.control.list_commands(
                after=self._cursor, limit=_COMMAND_PAGE_SIZE
            )
            records = page.records
            if len(records) > _COMMAND_PAGE_SIZE:
                raise ProductRuntimeOwnerLoopError("command page exceeded its bound")
            if records:
                self._cursor = RuntimeControlCommandCursor(
                    storage_revision=records[-1].storage_revision,
                    command_id=records[-1].record.command.command_id,
                )
            next_cursor = page.next_cursor
            if next_cursor is not None:
                if not records or next_cursor != self._cursor:
                    raise ProductRuntimeOwnerLoopError("command cursor did not advance exactly")

            for revision in records:
                command_id = revision.record.command.command_id
                current = self._generation.resources.control.get_command(command_id)
                if (
                    current is not None
                    and current.outcome == "PENDING"
                    and current.command.operation == "STOP"
                    and current.command.runtime_id == self._generation.owner_identity.runtime_id
                    and current.command.target_generation
                    == self._generation.owner_identity.generation
                ):
                    return command_id, next_cursor is None

            if next_cursor is None:
                return None, True
        return None, False

    async def _stop_and_drain(
        self,
        command_id: str,
        active: asyncio.Task[object] | None,
    ) -> ProductRuntimeOwnerResult:
        deadline = time.monotonic() + self._drain_timeout
        stop_task = asyncio.create_task(self._generation.stop(command_id))
        self._pending_tasks.add(stop_task)
        stop_task.add_done_callback(self._pending_tasks.discard)
        done, _ = await asyncio.wait({stop_task}, timeout=max(0.0, deadline - time.monotonic()))
        if not done:
            return await self._uncertain("owner loop control or scheduler state is uncertain")
        try:
            stop_task.result()
        except Exception:
            return await self._uncertain("owner loop control or scheduler state is uncertain")

        if active is not None:
            active_done, _ = await asyncio.wait(
                {active}, timeout=max(0.0, deadline - time.monotonic())
            )
            if not active_done:
                return await self._uncertain("owner loop control or scheduler state is uncertain")
            try:
                turn = active.result()
            except _SubmissionStoreBusy:
                # The request stays QUEUED for the next START, like any submission left queued.
                turn = ProductSchedulerTurn(status="IDLE")
            except Exception:
                return await self._uncertain("owner loop control or scheduler state is uncertain")
            status = getattr(turn, "status", None)
            if status == "FENCED" and not (
                self._generation.stop_committed and self._generation.cancellation.is_set()
            ):
                return await self._uncertain("owner loop control or scheduler state is uncertain")
            if status not in (
                "IDLE",
                "RECOVERING",
                "VISITED",
                "RECONCILED",
                "SCANNING",
                "DELIVERED",
                "RECOVERY_PARKED",
                "CLOSED",
                "STOPPED",
                "FENCED",
            ):
                return await self._uncertain("owner loop control or scheduler state is uncertain")

        try:
            receipt = self._confirm_stop(command_id)
        except Exception:
            return await self._uncertain("owner loop control or scheduler state is uncertain")
        if receipt:
            return ProductRuntimeOwnerResult(status="STOPPED", stop_command_id=command_id)
        result = await self._uncertain("owner loop control or scheduler state is uncertain")
        return ProductRuntimeOwnerResult(
            status=result.status,
            stop_command_id=command_id,
            reason=result.reason,
        )

    def _confirm_stop(self, command_id: str) -> bool:
        generation = self._generation
        resources = generation.resources
        identity = generation.owner_identity
        write_id: str | None = None
        for _attempt in range(_MAX_CAS_ATTEMPTS):
            self._validate_stopping(command_id)
            head = resources.control.get_head()
            write_id = f"product-owner-confirm-stop.{uuid.uuid4().hex}"
            request = RuntimeControlWriteRequest(
                write_id=write_id,
                runtime_id=identity.runtime_id,
                expected_revision=head.revision,
                operation=ConfirmStop(command_id=command_id, owner_identity=identity),
            )
            try:
                resources.control.apply(request)
            except RuntimeControlStoreConflict as error:
                if str(error) == "expected Runtime control revision is stale":
                    continue
                return self._verify_confirmed(command_id, write_id)
            except Exception:
                return self._verify_confirmed(command_id, write_id)
            return self._verify_confirmed(command_id, write_id)
        return False

    def _validate_stopping(self, command_id: str) -> None:
        generation = self._generation
        resources = generation.resources
        identity = generation.owner_identity
        generation._owner_lock.validate_for_root(
            resources.paths.state_root, (resources.root_device, resources.root_inode)
        )
        resources.validate()
        head = resources.control.get_head()
        if (
            head.runtime_id != identity.runtime_id
            or head.recovery_only
            or head.owner is None
            or head.owner.identity != identity
            or head.owner.state != "STOPPING"
            or head.owner.process != read_current_process_identity()
            or head.stop_command is None
            or head.stop_command.command.command_id != command_id
            or head.stop_command.outcome != "PENDING"
        ):
            raise ProductRuntimeOwnerLoopError("durable STOPPING state is not exact")
        command = resources.control.get_command(command_id)
        if (
            command is None
            or command.outcome != "PENDING"
            or command.command.operation != "STOP"
            or command.command.runtime_id != identity.runtime_id
            or command.command.target_generation != identity.generation
        ):
            raise ProductRuntimeOwnerLoopError("pending STOP identity changed")
        generation._owner_lock.validate_for_root(
            resources.paths.state_root, (resources.root_device, resources.root_inode)
        )
        resources.validate_storage()

    def _verify_confirmed(self, command_id: str, write_id: str) -> bool:
        resources = self._generation.resources
        identity = self._generation.owner_identity
        try:
            self._generation._owner_lock.validate_for_root(
                resources.paths.state_root, (resources.root_device, resources.root_inode)
            )
            resources.validate_storage()
            receipt = resources.control.get_receipt(write_id)
            head = resources.control.get_head()
            command = resources.control.get_command(command_id)
            return bool(
                receipt is not None
                and receipt.operation == "CONFIRM_STOP"
                and receipt.result == "APPLIED"
                and receipt.runtime_id == identity.runtime_id
                and receipt.owner_ref is not None
                and receipt.owner_ref.entity_id == f"generation.{identity.generation}"
                and receipt.command_refs
                and any(ref.entity_id == command_id for ref in receipt.command_refs)
                and head.runtime_id == identity.runtime_id
                and not head.recovery_only
                and head.owner is not None
                and head.owner.identity == identity
                and head.owner.state == "STOPPED"
                and head.stop_command is None
                and command is not None
                and command.outcome == "SUCCEEDED"
                and command.command.operation == "STOP"
                and command.command.target_generation == identity.generation
            )
        except Exception:
            return False

    async def _uncertain(self, reason: str) -> ProductRuntimeOwnerResult:
        await self._generation.fail_closed("owner loop control or scheduler state is uncertain")
        while True:
            # A finished task whose discard callback has not run yet must be dropped here:
            # gather() over only-finished tasks does not yield, so waiting on it would spin.
            self._pending_tasks.difference_update(
                [task for task in self._pending_tasks if task.done()]
            )
            if not self._pending_tasks:
                break
            await asyncio.gather(*tuple(self._pending_tasks), return_exceptions=True)
        return ProductRuntimeOwnerResult(status="UNKNOWN", reason=reason)


class _MonitoredProductTaskResumeRunner:
    """Route forward resume visits through the owner active-Task cancellation monitor."""

    def __init__(
        self,
        owner: ProductRuntimeOwnerLoop,
        runner: ProductTaskResumeRunnerPort,
    ) -> None:
        self._owner = owner
        self._runner = runner

    @property
    def project_id(self) -> str:
        return self._runner.project_id

    async def deliver_resume_request(
        self,
        request: Any,
        key: TaskKey,
        resume_store: Any,
        *,
        runtime_id: str,
        owner_generation: int,
        cancellation: asyncio.Event | None = None,
    ) -> Any:
        async def visit(task_cancellation: asyncio.Event | None) -> Any:
            return await self._runner.deliver_resume_request(
                request,
                key,
                resume_store,
                runtime_id=runtime_id,
                owner_generation=owner_generation,
                cancellation=task_cancellation,
            )

        async def complete_drained_claim() -> Any:
            from agent_harness.core.product_runner import ProductTaskResumeDeliveryResult

            result = await self._runner.complete_drained_resume_claim(
                request,
                key,
                resume_store,
                runtime_id=runtime_id,
                owner_generation=owner_generation,
            )
            if result.status == "DELIVERED":
                return ProductTaskResumeDeliveryResult(status="DELIVERED", claim=result.claim)
            if result.status == "UNRESOLVED":
                return ProductTaskResumeDeliveryResult(status="RECOVERY_PARKED", claim=result.claim)
            if result.status == "DEFERRED":
                if result.reason == "PROCESS_USE_CLOSED":
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED"
                    )
                raise ProductRuntimeOwnerLoopError(
                    "drained resume claim could not be finalized from the terminal Task"
                )
            raise ProductRuntimeOwnerLoopError(
                "drained resume claim reconciliation returned an invalid status"
            )

        stop_event = cancellation or self._owner._generation.cancellation
        return await self._owner._run_task_visit_with_cancellation(
            key,
            visit,
            stop_event,
            after_task_cancellation=complete_drained_claim,
        )

    async def reconcile_resume_claim(
        self,
        request: Any,
        key: TaskKey,
        resume_store: Any,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> Any:
        return await self._runner.reconcile_resume_claim(
            request,
            key,
            resume_store,
            runtime_id=runtime_id,
            owner_generation=owner_generation,
        )

    async def complete_drained_resume_claim(
        self,
        request: Any,
        key: TaskKey,
        resume_store: Any,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> Any:
        return await self._runner.complete_drained_resume_claim(
            request,
            key,
            resume_store,
            runtime_id=runtime_id,
            owner_generation=owner_generation,
        )


__all__ = [
    "ProductRuntimeOwnerLoop",
    "ProductRuntimeOwnerLoopError",
    "ProductRuntimeOwnerResult",
]
