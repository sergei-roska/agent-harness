"""Durable Product Task cancellation intent contracts and storage port."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol

from pydantic import Field, model_validator

from agent_harness.contracts import ProductTaskCancellationRequest
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.state.interfaces import StorageError

_Sequence = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_Watermark = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
ProductTaskCancellationRequestState = Literal["REQUESTED"]


class ProductTaskCancellationInvalidInput(StorageError):
    """A caller supplied an invalid Product Task cancellation argument."""


class ProductTaskCancellationConflict(StorageError):
    """A Product Task cancellation identity conflicts with retained facts."""


class ProductTaskCancellationStoreFull(StorageError):
    """The signed-64-bit Product Task cancellation sequence cannot advance."""


class ProductTaskCancellationReceipt(ContractModel):
    """Durable request identity, separate from Task and provider outcomes."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    sequence: _Sequence
    request_sha256: str = Field(
        strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"
    )
    recorded_at: AwareUtcTimestamp
    request_status: ProductTaskCancellationRequestState = "REQUESTED"


class StoredProductTaskCancellation(ContractModel):
    """Immutable cancellation intent and its storage receipt."""

    request: ProductTaskCancellationRequest
    receipt: ProductTaskCancellationReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredProductTaskCancellation:
        if (
            self.request.project_id != self.receipt.project_id
            or self.request.task_id != self.receipt.task_id
            or self.request.client_request_id != self.receipt.client_request_id
            or self.request.request_sha256 != self.receipt.request_sha256
            or self.receipt.request_status != "REQUESTED"
        ):
            raise ValueError("stored cancellation request and receipt do not agree")
        return self


class ProductTaskCancellationPageCursor(ContractModel):
    """Opaque Task-scoped cursor pinned to an accepted-request high-water mark."""

    project_id: OpaqueId
    task_id: OpaqueId
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> ProductTaskCancellationPageCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("Product Task cancellation cursor range is invalid")
        return self


class ProductTaskCancellationProjectPageCursor(ContractModel):
    """Opaque Project cursor over global acceptance order and a pinned high-water mark."""

    project_id: OpaqueId
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> ProductTaskCancellationProjectPageCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("Product Task cancellation Project cursor range is invalid")
        return self


class ProductTaskCancellationPage(ContractModel):
    """One bounded, ordered page of immutable Task-scoped cancellation intents."""

    project_id: OpaqueId
    task_id: OpaqueId
    requests: tuple[StoredProductTaskCancellation, ...] = Field(max_length=64)
    through_sequence: _Watermark
    next_cursor: ProductTaskCancellationPageCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> ProductTaskCancellationPage:
        sequences = tuple(item.receipt.sequence for item in self.requests)
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("Product Task cancellation page must be strictly ordered")
        if any(
            item.request.project_id != self.project_id
            or item.request.task_id != self.task_id
            or item.receipt.sequence > self.through_sequence
            for item in self.requests
        ):
            raise ValueError("Product Task cancellation page has mismatched scope or watermark")
        if self.next_cursor is not None and (
            not sequences
            or self.next_cursor.project_id != self.project_id
            or self.next_cursor.task_id != self.task_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != sequences[-1]
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("Product Task cancellation cursor does not match its page")
        return self


class ProductTaskCancellationProjectPage(ContractModel):
    """One bounded Project-filtered page over the global cancellation sequence."""

    project_id: OpaqueId
    requests: tuple[StoredProductTaskCancellation, ...] = Field(max_length=64)
    after_sequence: _Watermark
    scanned_through_sequence: _Watermark
    through_sequence: _Watermark
    next_cursor: ProductTaskCancellationProjectPageCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> ProductTaskCancellationProjectPage:
        sequences = tuple(item.receipt.sequence for item in self.requests)
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("Product Task cancellation Project page must be strictly ordered")
        if not self.after_sequence <= self.scanned_through_sequence <= self.through_sequence:
            raise ValueError("Product Task cancellation Project page watermark is invalid")
        if any(
            item.request.project_id != self.project_id
            or not self.after_sequence < item.receipt.sequence <= self.scanned_through_sequence
            for item in self.requests
        ):
            raise ValueError("Product Task cancellation Project page has mismatched scope or range")
        if self.next_cursor is None:
            if self.scanned_through_sequence != self.through_sequence:
                raise ValueError("a completed Product Task cancellation scan must reach high-water")
        elif (
            self.next_cursor.project_id != self.project_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != self.scanned_through_sequence
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("Product Task cancellation Project cursor does not match its page")
        return self


class ProductTaskCancellationStore(Protocol):
    """Existing-only Product cancellation intent storage; it grants no dispatch authority."""

    def register(self, request_json: bytes) -> StoredProductTaskCancellation: ...

    def get_by_identity(
        self, project_id: str, task_id: str, client_request_id: str
    ) -> StoredProductTaskCancellation | None: ...

    def list_for_task(
        self,
        project_id: str,
        task_id: str,
        *,
        limit: int = 64,
        cursor: ProductTaskCancellationPageCursor | None = None,
    ) -> ProductTaskCancellationPage: ...

    def list_for_project(
        self,
        project_id: str,
        *,
        limit: int = 64,
        cursor: ProductTaskCancellationProjectPageCursor | None = None,
    ) -> ProductTaskCancellationProjectPage: ...


__all__ = [
    "ProductTaskCancellationConflict",
    "ProductTaskCancellationInvalidInput",
    "ProductTaskCancellationPage",
    "ProductTaskCancellationPageCursor",
    "ProductTaskCancellationProjectPage",
    "ProductTaskCancellationProjectPageCursor",
    "ProductTaskCancellationReceipt",
    "ProductTaskCancellationRequestState",
    "ProductTaskCancellationStore",
    "ProductTaskCancellationStoreFull",
    "StoredProductTaskCancellation",
]
