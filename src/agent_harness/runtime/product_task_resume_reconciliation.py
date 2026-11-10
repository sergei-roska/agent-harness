"""Bounded delivery of queued Product Task resume requests by the Runtime owner."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import TypeAdapter

from agent_harness.contracts.common import OpaqueId
from agent_harness.state import TaskKey
from agent_harness.state.product_task_resumes import (
    ProductTaskResumePage,
    ProductTaskResumePageCursor,
    ProductTaskResumeStore,
    StoredProductTaskResumeRequest,
)

_ID = TypeAdapter(OpaqueId)

if TYPE_CHECKING:
    from agent_harness.core.product_runner import (
        ProductTaskResumeDeliveryResult,
        ProductTaskResumeReconciliationResult,
    )


class ProductTaskResumeRunnerPort(Protocol):
    """The recovery-first methods required for owner delivery."""

    @property
    def project_id(self) -> str: ...

    async def deliver_resume_request(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
        cancellation: asyncio.Event | None = None,
    ) -> ProductTaskResumeDeliveryResult: ...

    async def reconcile_resume_claim(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> ProductTaskResumeReconciliationResult: ...

    async def complete_drained_resume_claim(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> ProductTaskResumeReconciliationResult: ...


ProductTaskResumeDeliveryStatus = Literal[
    "IDLE", "SCANNING", "DEFERRED", "DELIVERED", "RECOVERY_PARKED", "RECONCILED"
]


@dataclass(frozen=True)
class ProductTaskResumeDeliveryOutcome:
    """One bounded owner action for a retained resume request."""

    status: ProductTaskResumeDeliveryStatus
    project_id: str | None = None
    task_id: str | None = None
    request_id: str | None = None
    detail: str | None = None


class ProductTaskResumeReconciliationError(Exception):
    """A queued request or its authoritative claim projection is inconsistent."""


class ProductTaskResumeReconciler:
    """Deliver or recover one oldest queued resume request under the runner's fences."""

    def __init__(
        self,
        *,
        project_id: str,
        resume_store: ProductTaskResumeStore,
        runner: ProductTaskResumeRunnerPort,
        runtime_id: str,
        owner_generation: int,
    ) -> None:
        if not isinstance(project_id, str) or not project_id:
            raise ValueError("project_id must be non-empty")
        if not isinstance(runtime_id, str) or not runtime_id:
            raise ValueError("runtime_id must be non-empty")
        if type(owner_generation) is not int or owner_generation < 1:
            raise ValueError("owner_generation must be positive")
        if runner.project_id != project_id:
            raise ValueError("runner Project does not match the resume reconciler")
        if not callable(getattr(runner, "deliver_resume_request", None)) or not callable(
            getattr(runner, "reconcile_resume_claim", None)
        ):
            raise ValueError("runner is missing a required resume delivery call")
        self._project_id = _ID.validate_python(project_id)
        self._resume_store = resume_store
        self._runner = runner
        self._runtime_id = _ID.validate_python(runtime_id)
        self._owner_generation = owner_generation
        self._page_cursor: ProductTaskResumePageCursor | None = None

    async def deliver_one(self) -> ProductTaskResumeDeliveryOutcome:
        """Inspect one bounded page and perform at most one owner action."""
        try:
            cursor = self._page_cursor
            page = self._resume_store.list_queued(self._project_id, page_size=1, after=cursor)
            self._validate_page(page, cursor)
            if not page.items:
                self._page_cursor = page.next_cursor
                if page.next_cursor is not None:
                    return ProductTaskResumeDeliveryOutcome(
                        status="SCANNING", project_id=self._project_id
                    )
                self._page_cursor = None
                return ProductTaskResumeDeliveryOutcome(status="IDLE", project_id=self._project_id)
            request = page.items[0]
            self._validate_request(request)
            key = TaskKey(project_id=self._project_id, task_id=request.request.task_id)

            if request.receipt.latest_claim_id is not None:
                claim = self._resume_store.get_claim(
                    self._project_id,
                    request.request.task_id,
                    request.request.client_request_id,
                    request.receipt.latest_claim_id,
                )
                if claim is None:
                    raise ProductTaskResumeReconciliationError(
                        "resume request references a missing retained claim"
                    )
                if claim.latest_event_kind != request.receipt.latest_claim_event_kind:
                    raise ProductTaskResumeReconciliationError(
                        "resume claim does not match its request projection"
                    )
                if claim.latest_event_kind == "ADMITTED":
                    recovery_result = await self._runner.reconcile_resume_claim(
                        request,
                        key,
                        self._resume_store,
                        runtime_id=self._runtime_id,
                        owner_generation=self._owner_generation,
                    )
                    if recovery_result.status == "NO_DISPATCH":
                        return self._outcome("RECONCILED", request, "NO_DISPATCH")
                    if recovery_result.status in {"UNRESOLVED", "DELIVERED"}:
                        return self._outcome(
                            "RECONCILED", request, recovery_result.status, page=page
                        )
                    if recovery_result.status == "DEFERRED":
                        return self._outcome("DEFERRED", request, recovery_result.reason)
                    raise ProductTaskResumeReconciliationError(
                        "resume claim reconciliation returned an invalid status"
                    )
                if claim.latest_event_kind not in {"NO_DISPATCH"}:
                    raise ProductTaskResumeReconciliationError(
                        "queued resume request has a non-retryable claim"
                    )

            delivery_result = await self._runner.deliver_resume_request(
                request,
                key,
                self._resume_store,
                runtime_id=self._runtime_id,
                owner_generation=self._owner_generation,
            )
            if delivery_result.status == "DEFERRED":
                return self._outcome("DEFERRED", request, delivery_result.reason)
            if delivery_result.status == "DELIVERED":
                return self._outcome("DELIVERED", request, page=page)
            if delivery_result.status == "RECOVERY_PARKED":
                return self._outcome("RECOVERY_PARKED", request, page=page)
            raise ProductTaskResumeReconciliationError("resume delivery returned an invalid status")
        except ProductTaskResumeReconciliationError:
            raise
        except Exception as error:
            raise ProductTaskResumeReconciliationError(
                f"resume delivery failed ({type(error).__name__})"
            ) from error

    def _validate_page(
        self, page: ProductTaskResumePage, cursor: ProductTaskResumePageCursor | None
    ) -> None:
        if (
            type(page) is not ProductTaskResumePage
            or page.project_id != self._project_id
            or len(page.items) > 1
            or (cursor is not None and page.through_sequence != cursor.through_sequence)
        ):
            raise ProductTaskResumeReconciliationError("resume queue page is invalid")
        after_sequence = 0 if cursor is None else cursor.after_sequence
        if any(
            item.receipt.sequence <= after_sequence or item.receipt.sequence > page.through_sequence
            for item in page.items
        ):
            raise ProductTaskResumeReconciliationError("resume queue page did not advance")
        if page.next_cursor is not None and (
            page.next_cursor.project_id != self._project_id
            or page.next_cursor.through_sequence != page.through_sequence
            or page.next_cursor.after_sequence <= after_sequence
        ):
            raise ProductTaskResumeReconciliationError("resume queue cursor is invalid")

    def _validate_request(self, request: StoredProductTaskResumeRequest) -> None:
        if (
            type(request) is not StoredProductTaskResumeRequest
            or request.request.project_id != self._project_id
            or request.receipt.project_id != self._project_id
            or request.receipt.delivery_state != "QUEUED"
        ):
            raise ProductTaskResumeReconciliationError("resume request scope is invalid")
        if request.receipt.latest_claim_id is None and (
            request.receipt.latest_claim_event_kind is not None
        ):
            raise ProductTaskResumeReconciliationError("resume claim projection is invalid")

    def _outcome(
        self,
        status: ProductTaskResumeDeliveryStatus,
        request: StoredProductTaskResumeRequest,
        detail: str | None = None,
        *,
        page: ProductTaskResumePage | None = None,
    ) -> ProductTaskResumeDeliveryOutcome:
        if page is not None:
            self._page_cursor = page.next_cursor
        return ProductTaskResumeDeliveryOutcome(
            status=status,
            project_id=self._project_id,
            task_id=request.request.task_id,
            request_id=request.request.client_request_id,
            detail=detail,
        )


__all__ = [
    "ProductTaskResumeDeliveryOutcome",
    "ProductTaskResumeReconciler",
    "ProductTaskResumeReconciliationError",
    "ProductTaskResumeRunnerPort",
]
