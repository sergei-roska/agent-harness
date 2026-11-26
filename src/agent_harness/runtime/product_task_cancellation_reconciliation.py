"""Bounded delivery of queued Product Task cancellation intents by the Runtime owner."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import TypeAdapter

from agent_harness.contracts.common import OpaqueId
from agent_harness.state import (
    ProductTaskCancellationProjectPage,
    ProductTaskCancellationProjectPageCursor,
    ProductTaskCancellationStore,
    StoredProductTaskCancellation,
    TaskKey,
)

_ID = TypeAdapter(OpaqueId)
_TERMINAL_TASK_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})

if TYPE_CHECKING:
    from agent_harness.core.product_runner import ProductTaskCancellationResult


class ProductTaskCancellationRunnerPort(Protocol):
    """The owner-only ProductRunner call required for cancellation delivery."""

    @property
    def project_id(self) -> str: ...

    async def cancel_task(
        self,
        request: StoredProductTaskCancellation,
        key: TaskKey,
        cancellation_store: ProductTaskCancellationStore,
        *,
        owner_generation: int,
    ) -> ProductTaskCancellationResult: ...


ProductTaskCancellationDeliveryStatus = Literal[
    "IDLE", "SCANNING", "DEFERRED", "CLOSED", "RECOVERY_PARKED"
]


@dataclass(frozen=True)
class ProductTaskCancellationDeliveryOutcome:
    """One bounded cancellation-queue observation or Task action."""

    status: ProductTaskCancellationDeliveryStatus
    project_id: str | None = None
    task_id: str | None = None
    request_id: str | None = None
    task_state: str | None = None
    detail: str | None = None


class ProductTaskCancellationReconciliationError(Exception):
    """A retained request page or its Task scope is inconsistent."""


class ProductTaskCancellationReconciler:
    """Inspect Project requests fairly and apply at most one cancellation per owner turn."""

    def __init__(
        self,
        *,
        project_id: str,
        cancellation_store: ProductTaskCancellationStore,
        runner: ProductTaskCancellationRunnerPort,
        owner_generation: int,
    ) -> None:
        if not isinstance(project_id, str) or not project_id:
            raise ValueError("project_id must be non-empty")
        if type(owner_generation) is not int or owner_generation < 1:
            raise ValueError("owner_generation must be positive")
        if runner.project_id != project_id:
            raise ValueError("runner Project does not match the cancellation reconciler")
        if not callable(getattr(runner, "cancel_task", None)):
            raise ValueError("runner is missing the Product Task cancellation call")
        if not callable(getattr(cancellation_store, "list_for_project", None)):
            raise ValueError("cancellation store must support Project pages")
        self._project_id = _ID.validate_python(project_id)
        self._cancellation_store = cancellation_store
        self._runner = runner
        self._owner_generation = owner_generation
        self._cursor: ProductTaskCancellationProjectPageCursor | None = None
        self._page_cursor: ProductTaskCancellationProjectPageCursor | None = None
        self._buffer: deque[StoredProductTaskCancellation] = deque()
        self._terminal_sequences: set[int] = set()

    async def reconcile_one(self) -> ProductTaskCancellationDeliveryOutcome:
        """Scan bounded pages and perform at most one mutating Task cancellation action."""
        try:
            inspected = 0
            while inspected < 64:
                if not self._buffer:
                    if self._page_cursor is not None:
                        self._cursor = self._page_cursor
                        self._page_cursor = None
                    cursor = self._cursor
                    page = self._cancellation_store.list_for_project(
                        self._project_id, limit=64, cursor=cursor
                    )
                    self._validate_page(page, cursor)
                    self._buffer.extend(page.requests)
                    self._page_cursor = page.next_cursor
                    if not self._buffer:
                        if self._page_cursor is not None:
                            self._cursor = self._page_cursor
                            self._page_cursor = None
                            return ProductTaskCancellationDeliveryOutcome(
                                status="SCANNING", project_id=self._project_id
                            )
                        self._cursor = None
                        return ProductTaskCancellationDeliveryOutcome(
                            status="IDLE", project_id=self._project_id
                        )

                request = self._buffer.popleft()
                inspected += 1
                self._advance_after_inspection()
                sequence = request.receipt.sequence
                if sequence not in self._terminal_sequences:
                    key = TaskKey(
                        project_id=self._project_id,
                        task_id=request.request.task_id,
                    )
                    result = await self._runner.cancel_task(
                        request,
                        key,
                        self._cancellation_store,
                        owner_generation=self._owner_generation,
                    )
                    if result.status == "DEFERRED":
                        return self._outcome("DEFERRED", request, result.task_state, result.detail)
                    if result.status == "RECOVERY_PARKED":
                        return self._outcome(
                            "RECOVERY_PARKED", request, result.task_state, result.detail
                        )
                    if result.status == "CLOSED":
                        return self._outcome("CLOSED", request, result.task_state, result.detail)
                    if result.status != "UNCHANGED":
                        raise ProductTaskCancellationReconciliationError(
                            "ProductRunner returned an invalid cancellation status"
                        )
                    if result.task_state in _TERMINAL_TASK_STATES:
                        self._terminal_sequences.add(sequence)
                if not self._buffer and self._cursor is None and self._page_cursor is None:
                    return ProductTaskCancellationDeliveryOutcome(
                        status="IDLE", project_id=self._project_id
                    )

            if self._buffer or self._cursor is not None or self._page_cursor is not None:
                return ProductTaskCancellationDeliveryOutcome(
                    status="SCANNING", project_id=self._project_id
                )
            return ProductTaskCancellationDeliveryOutcome(
                status="IDLE", project_id=self._project_id
            )
        except ProductTaskCancellationReconciliationError:
            raise
        except Exception as error:
            raise ProductTaskCancellationReconciliationError(
                f"cancellation delivery failed ({type(error).__name__})"
            ) from error

    def _advance_after_inspection(self) -> None:
        if not self._buffer:
            self._cursor = self._page_cursor
            self._page_cursor = None
            if self._cursor is None:
                # The pinned pass is complete; the next call obtains a fresh high-water mark.
                self._cursor = None

    def _validate_page(
        self,
        page: ProductTaskCancellationProjectPage,
        cursor: ProductTaskCancellationProjectPageCursor | None,
    ) -> None:
        if (
            type(page) is not ProductTaskCancellationProjectPage
            or page.project_id != self._project_id
            or len(page.requests) > 64
            or (cursor is not None and page.through_sequence != cursor.through_sequence)
            or (cursor is not None and page.after_sequence != cursor.after_sequence)
        ):
            raise ProductTaskCancellationReconciliationError("cancellation Project page is invalid")
        after = 0 if cursor is None else cursor.after_sequence
        if page.after_sequence != after:
            raise ProductTaskCancellationReconciliationError(
                "cancellation Project page did not start at its cursor"
            )
        sequences = tuple(item.receipt.sequence for item in page.requests)
        if sequences != tuple(sorted(set(sequences))) or any(
            item.request.project_id != self._project_id
            or item.receipt.project_id != self._project_id
            or item.receipt.request_status != "REQUESTED"
            or not after < item.receipt.sequence <= page.scanned_through_sequence
            for item in page.requests
        ):
            raise ProductTaskCancellationReconciliationError(
                "cancellation Project page contains an invalid request"
            )
        if page.next_cursor is not None and (
            page.next_cursor.project_id != self._project_id
            or page.next_cursor.through_sequence != page.through_sequence
            or page.next_cursor.after_sequence != page.scanned_through_sequence
            or page.next_cursor.after_sequence <= after
        ):
            raise ProductTaskCancellationReconciliationError(
                "cancellation Project cursor is invalid"
            )

    def _outcome(
        self,
        status: ProductTaskCancellationDeliveryStatus,
        request: StoredProductTaskCancellation,
        task_state: str,
        detail: str,
    ) -> ProductTaskCancellationDeliveryOutcome:
        return ProductTaskCancellationDeliveryOutcome(
            status=status,
            project_id=self._project_id,
            task_id=request.request.task_id,
            request_id=request.request.client_request_id,
            task_state=task_state,
            detail=detail or None,
        )


__all__ = [
    "ProductTaskCancellationDeliveryOutcome",
    "ProductTaskCancellationReconciler",
    "ProductTaskCancellationReconciliationError",
    "ProductTaskCancellationRunnerPort",
]
