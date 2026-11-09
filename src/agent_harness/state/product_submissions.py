"""Durable Product Task submission queue contracts and port."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol

from pydantic import Field, StringConstraints, field_validator, model_validator

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    OpaqueId,
    PositiveRevision,
)
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.state.interfaces import StorageError

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_Sequence = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_CursorSequence = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
ProductSubmissionDeliveryState = Literal["QUEUED", "RECONCILED"]


class ProductSubmissionInvalidInput(StorageError):
    """A caller supplied an invalid Product submission storage argument."""


class ProductSubmissionConflict(StorageError):
    """A Product submission identity or reconciliation fact conflicts with retained data."""


class ProductSubmissionStoreFull(StorageError):
    """The signed SQLite acceptance sequence cannot advance."""


class ProductSubmissionReceipt(ContractModel):
    """Stable submission identity, snapshot pin and delivery projection."""

    project_id: OpaqueId
    client_request_id: OpaqueId
    task_id: OpaqueId
    snapshot_id: OpaqueId
    sequence: _Sequence
    request_sha256: _Digest
    recorded_at: AwareUtcTimestamp
    delivery_state: ProductSubmissionDeliveryState
    task_revision: PositiveRevision | None = None
    initial_run_id: OpaqueId | None = None
    reconciled_at: AwareUtcTimestamp | None = None

    @model_validator(mode="after")
    def validate_delivery(self) -> ProductSubmissionReceipt:
        evidence = (self.task_revision, self.initial_run_id, self.reconciled_at)
        if self.delivery_state == "QUEUED" and any(item is not None for item in evidence):
            raise ValueError("queued submissions cannot contain reconciliation evidence")
        if self.delivery_state == "RECONCILED" and any(item is None for item in evidence):
            raise ValueError("reconciled submissions require Task and Run evidence")
        return self


class StoredProductSubmission(ContractModel):
    """The normalized immutable request and its stable delivery receipt."""

    request: ProductTaskSubmissionRequest
    receipt: ProductSubmissionReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredProductSubmission:
        if (
            self.request.project_id != self.receipt.project_id
            or self.request.client_request_id != self.receipt.client_request_id
            or self.request.request_sha256 != self.receipt.request_sha256
        ):
            raise ValueError("stored Product request and receipt do not agree")
        return self


class ProductSubmissionPageCursor(ContractModel):
    """Project-scoped queue position pinned to an acceptance high-water mark."""

    project_id: OpaqueId
    after_sequence: _CursorSequence
    through_sequence: _CursorSequence

    @model_validator(mode="after")
    def validate_range(self) -> ProductSubmissionPageCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("submission page cursor range is invalid")
        return self


class ProductSubmissionPage(ContractModel):
    """One bounded page of currently queued Project submissions."""

    project_id: OpaqueId
    items: tuple[StoredProductSubmission, ...] = Field(max_length=64)
    through_sequence: _CursorSequence
    next_cursor: ProductSubmissionPageCursor | None = None

    @field_validator("items", mode="before")
    @classmethod
    def require_ordered_items(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            raise ValueError("submission page items must be an ordered list or tuple")
        return value

    @model_validator(mode="after")
    def validate_page(self) -> ProductSubmissionPage:
        sequences = tuple(item.receipt.sequence for item in self.items)
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("submission page sequences must be strictly increasing")
        if any(
            item.request.project_id != self.project_id
            or item.receipt.delivery_state != "QUEUED"
            or item.receipt.sequence > self.through_sequence
            for item in self.items
        ):
            raise ValueError("submission page contains an out-of-scope item")
        if self.next_cursor is not None and (
            not sequences
            or self.next_cursor.project_id != self.project_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != sequences[-1]
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("submission page cursor does not match the page")
        return self


class ProductSubmissionStore(Protocol):
    """Synchronous Product-only durable submission queue port."""

    def register(self, request_json: bytes, snapshot_id: str) -> StoredProductSubmission: ...

    def get_by_request(
        self, project_id: str, client_request_id: str
    ) -> StoredProductSubmission | None: ...

    def get_by_task(self, project_id: str, task_id: str) -> StoredProductSubmission | None: ...

    def list_queued(
        self,
        project_id: str,
        *,
        page_size: int = 64,
        after: ProductSubmissionPageCursor | None = None,
    ) -> ProductSubmissionPage: ...

    def mark_reconciled(
        self,
        project_id: str,
        task_id: str,
        *,
        task_revision: int,
        initial_run_id: str,
    ) -> StoredProductSubmission:
        """Record only after the caller verifies the exact Task and initial Run."""
        ...


__all__ = [
    "ProductSubmissionConflict",
    "ProductSubmissionDeliveryState",
    "ProductSubmissionInvalidInput",
    "ProductSubmissionPage",
    "ProductSubmissionPageCursor",
    "ProductSubmissionReceipt",
    "ProductSubmissionStore",
    "ProductSubmissionStoreFull",
    "StoredProductSubmission",
]
