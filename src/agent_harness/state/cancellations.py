"""Fixture cancellation request contracts and synchronous port."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Protocol

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import RunScope
from agent_harness.state.interfaces import StorageError

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_Sequence = Annotated[int, Field(strict=True, ge=1, le=1024)]
_Watermark = Annotated[int, Field(strict=True, ge=0, le=1024)]


class CancellationInvalidInput(StorageError):
    """A caller supplied an invalid cancellation-store argument."""


class CancellationConflict(StorageError):
    """A cancellation identity, Runtime or scope contradicts the retained request."""


class CancellationStoreFull(StorageError):
    """The fixed-capacity cancellation store cannot accept another request."""


class FixtureCancellationRequest(ContractModel):
    """One immutable user claim to cancel a submission; it carries no outcome."""

    request_id: OpaqueId
    submission_id: OpaqueId
    runtime_id: OpaqueId
    scope: RunScope
    actor_ref: OpaqueId
    requested_at: AwareUtcTimestamp

    @property
    def request_sha256(self) -> str:
        """Return a deterministic hash of the complete normalized request."""
        payload = json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(payload).hexdigest()


class FixtureCancellationReceipt(ContractModel):
    runtime_id: OpaqueId
    request_id: OpaqueId
    submission_id: OpaqueId
    scope: RunScope
    sequence: _Sequence
    request_sha256: _Digest
    recorded_at: AwareUtcTimestamp


class StoredFixtureCancellation(ContractModel):
    request: FixtureCancellationRequest
    receipt: FixtureCancellationReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredFixtureCancellation:
        if (
            self.request.runtime_id != self.receipt.runtime_id
            or self.request.request_id != self.receipt.request_id
            or self.request.submission_id != self.receipt.submission_id
            or self.request.scope != self.receipt.scope
            or self.request.request_sha256 != self.receipt.request_sha256
        ):
            raise ValueError("stored request and receipt do not agree")
        return self


class FixtureCancellationRegistration(ContractModel):
    """Result of a registration: the retained request and whether this call created it."""

    stored: StoredFixtureCancellation
    created: bool = Field(strict=True)


class FixtureCancellationSummary(ContractModel):
    receipt: FixtureCancellationReceipt
    actor_ref: OpaqueId
    requested_at: AwareUtcTimestamp


class FixtureCancellationCursor(ContractModel):
    runtime_id: OpaqueId
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> FixtureCancellationCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("cursor sequence range is invalid")
        return self


class FixtureCancellationPage(ContractModel):
    runtime_id: OpaqueId
    summaries: tuple[FixtureCancellationSummary, ...] = Field(max_length=64)
    through_sequence: _Watermark
    next_cursor: FixtureCancellationCursor | None

    @model_validator(mode="after")
    def validate_page(self) -> FixtureCancellationPage:
        sequences = tuple(item.receipt.sequence for item in self.summaries)
        if any(sequence > self.through_sequence for sequence in sequences):
            raise ValueError("page contains a sequence above its watermark")
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("page sequences must be strictly increasing")
        if any(item.receipt.runtime_id != self.runtime_id for item in self.summaries):
            raise ValueError("page summary Runtime does not match")
        if self.next_cursor is not None and (
            not sequences
            or self.next_cursor.runtime_id != self.runtime_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != sequences[-1]
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("page cursor does not match the page")
        return self


class FixtureCancellationStore(Protocol):
    def register(self, request: FixtureCancellationRequest) -> FixtureCancellationRegistration: ...

    def get_request(self, submission_id: str) -> StoredFixtureCancellation | None: ...

    def list_requests(
        self, *, limit: int = 64, cursor: FixtureCancellationCursor | None = None
    ) -> FixtureCancellationPage: ...


__all__ = [
    "CancellationConflict",
    "CancellationInvalidInput",
    "CancellationStoreFull",
    "FixtureCancellationCursor",
    "FixtureCancellationPage",
    "FixtureCancellationReceipt",
    "FixtureCancellationRegistration",
    "FixtureCancellationRequest",
    "FixtureCancellationStore",
    "FixtureCancellationSummary",
    "StoredFixtureCancellation",
]
