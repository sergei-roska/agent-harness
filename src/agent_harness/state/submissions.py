"""Opaque fixture submission catalog contracts and synchronous port."""

from __future__ import annotations

from typing import Annotated, Protocol

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.submission import FixtureSubmissionRequest
from agent_harness.state.interfaces import StorageError

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_Sequence = Annotated[int, Field(strict=True, ge=1, le=1024)]
_Watermark = Annotated[int, Field(strict=True, ge=0, le=1024)]


class SubmissionInvalidInput(StorageError):
    """A caller supplied an invalid catalog argument."""


class SubmissionConflict(StorageError):
    """An immutable submission identity or scoped Task is already occupied."""


class SubmissionCatalogFull(StorageError):
    """The fixed-capacity catalog cannot accept another submission."""


class FixtureSubmissionReceipt(ContractModel):
    runtime_id: OpaqueId
    submission_id: OpaqueId
    scope: RunScope
    sequence: _Sequence
    request_sha256: _Digest
    recorded_at: AwareUtcTimestamp


class StoredFixtureSubmission(ContractModel):
    request: FixtureSubmissionRequest
    receipt: FixtureSubmissionReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredFixtureSubmission:
        if (
            self.request.runtime_id != self.receipt.runtime_id
            or self.request.submission_id != self.receipt.submission_id
            or self.request.scope != self.receipt.scope
            or self.request.request_sha256 != self.receipt.request_sha256
        ):
            raise ValueError("stored request and receipt do not agree")
        return self


class FixtureSubmissionSummary(ContractModel):
    receipt: FixtureSubmissionReceipt
    actor_ref: OpaqueId
    requested_at: AwareUtcTimestamp
    spec_sha256: _Digest


class FixtureSubmissionCursor(ContractModel):
    runtime_id: OpaqueId
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> FixtureSubmissionCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("cursor sequence range is invalid")
        return self


class FixtureSubmissionPage(ContractModel):
    runtime_id: OpaqueId
    summaries: tuple[FixtureSubmissionSummary, ...] = Field(max_length=64)
    through_sequence: _Watermark
    next_cursor: FixtureSubmissionCursor | None

    @model_validator(mode="after")
    def validate_page(self) -> FixtureSubmissionPage:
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


class FixtureSubmissionStore(Protocol):
    def register(self, request: FixtureSubmissionRequest) -> StoredFixtureSubmission: ...

    def get_submission(self, submission_id: str) -> StoredFixtureSubmission | None: ...

    def list_submissions(
        self, *, limit: int = 64, cursor: FixtureSubmissionCursor | None = None
    ) -> FixtureSubmissionPage: ...


__all__ = [
    "FixtureSubmissionCursor",
    "FixtureSubmissionPage",
    "FixtureSubmissionReceipt",
    "FixtureSubmissionStore",
    "FixtureSubmissionSummary",
    "StoredFixtureSubmission",
    "SubmissionCatalogFull",
    "SubmissionConflict",
    "SubmissionInvalidInput",
]
