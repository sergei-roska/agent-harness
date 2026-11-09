"""Durable Product Task resume request and claim contracts."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Protocol

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts import ProductTaskResumeRequest, RunScope
from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    OpaqueId,
    PositiveRevision,
)
from agent_harness.state.interfaces import StorageError
from agent_harness.state.invocations import ProviderInvocationKey

_MAX_SIGNED_64 = 2**63 - 1
_Sequence = Annotated[int, Field(strict=True, ge=1, le=_MAX_SIGNED_64)]
_CursorSequence = Annotated[int, Field(strict=True, ge=0, le=_MAX_SIGNED_64)]
_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]

ProductTaskResumeRequestState = Literal["QUEUED", "DELIVERED", "UNRESOLVED"]
ProductTaskResumeClaimEventKind = Literal["ADMITTED", "NO_DISPATCH", "DELIVERED", "UNRESOLVED"]
ResumeInvocationObservation = Literal["ABSENT", "PRESENT"]
ResumeClaimEventOutcome = Literal[
    "RECOVERY_PARKED",
    "FORWARD_VISIT",
    "NO_OP",
    "DISPATCH_FENCED",
    "PRE_DISPATCH_ABSENT",
    "PRE_DISPATCH_PLANNED",
    "VERIFIED_NOT_STARTED",
    "DISPATCH_AMBIGUOUS",
    "JOURNAL_UNAVAILABLE",
    "TASK_SCOPE_MISMATCH",
]


class ProductTaskResumeInvalidInput(StorageError):
    """A caller supplied an invalid Product Task resume storage argument."""


class ProductTaskResumeConflict(StorageError):
    """A Product Task resume identity, claim or event conflicts with retained facts."""


class ProductTaskResumeStoreFull(StorageError):
    """A signed-64-bit Product Task resume sequence cannot advance."""


class ProductTaskResumeAttemptBaseline(ContractModel):
    """Exact caller observation for one Attempt's invocation before a claim."""

    attempt_id: OpaqueId
    invocation_key: ProviderInvocationKey
    invocation_observation: ResumeInvocationObservation
    invocation_sha256: _Digest | None = None

    @model_validator(mode="after")
    def validate_observation(self) -> ProductTaskResumeAttemptBaseline:
        if (self.invocation_observation == "ABSENT") != (self.invocation_sha256 is None):
            raise ValueError("invocation digest must match its observed presence")
        if self.invocation_key.attempt_id != self.attempt_id:
            raise ValueError("invocation key must belong to its Attempt")
        return self


class ProductTaskResumeBaseline(ContractModel):
    """Exact Task, Run and Attempt facts after recovery and before forward progress."""

    task_revision: PositiveRevision
    run_scope: RunScope | None = None
    run_revision: PositiveRevision | None = None
    attempts: tuple[ProductTaskResumeAttemptBaseline, ...] = Field(default=(), max_length=256)

    @model_validator(mode="after")
    def validate_baseline(self) -> ProductTaskResumeBaseline:
        if (self.run_scope is None) != (self.run_revision is None):
            raise ValueError("Run scope and revision must be retained together")
        attempt_ids = tuple(item.attempt_id for item in self.attempts)
        if len(attempt_ids) != len(set(attempt_ids)):
            raise ValueError("baseline Attempt IDs must be unique")
        if self.run_scope is None and self.attempts:
            raise ValueError("a baseline without a Run cannot contain Attempts")
        if self.run_scope is not None and any(
            item.invocation_key.scope != self.run_scope for item in self.attempts
        ):
            raise ValueError("baseline invocation key belongs to another Run")
        return self


class ProductTaskResumeClaimEventDraft(ContractModel):
    """Caller-verified event data; the store assigns its global sequence."""

    event_id: OpaqueId
    event_kind: ProductTaskResumeClaimEventKind
    recorded_at: AwareUtcTimestamp
    outcome: ResumeClaimEventOutcome | None = None
    task_revision: PositiveRevision | None = None
    run_scope: RunScope | None = None
    run_revision: PositiveRevision | None = None
    evidence_sha256: _Digest | None = None

    @model_validator(mode="after")
    def validate_event(self) -> ProductTaskResumeClaimEventDraft:
        if (self.run_scope is None) != (self.run_revision is None):
            raise ValueError("event Run scope and revision must be retained together")
        if self.event_kind == "ADMITTED":
            if any(
                item is not None
                for item in (
                    self.outcome,
                    self.task_revision,
                    self.run_scope,
                    self.run_revision,
                    self.evidence_sha256,
                )
            ):
                raise ValueError("ADMITTED event contains terminal evidence")
        elif self.event_kind == "NO_DISPATCH":
            if (
                self.outcome
                not in {
                    "PRE_DISPATCH_ABSENT",
                    "PRE_DISPATCH_PLANNED",
                    "VERIFIED_NOT_STARTED",
                }
                or self.task_revision is None
                or self.run_scope is None
                or self.evidence_sha256 is None
            ):
                raise ValueError("NO_DISPATCH event requires exact pre-dispatch evidence")
        elif self.event_kind == "DELIVERED":
            if self.outcome not in {"RECOVERY_PARKED", "FORWARD_VISIT", "NO_OP"} or (
                self.task_revision is None
            ):
                raise ValueError("DELIVERED event requires a settled owner outcome")
        elif self.event_kind == "UNRESOLVED":
            if self.outcome not in {
                "DISPATCH_FENCED",
                "DISPATCH_AMBIGUOUS",
                "JOURNAL_UNAVAILABLE",
                "TASK_SCOPE_MISMATCH",
            }:
                raise ValueError("UNRESOLVED event requires a bounded reason")
        return self


class ProductTaskResumeClaimEvent(ProductTaskResumeClaimEventDraft):
    """One immutable, globally sequenced claim event."""

    sequence: _Sequence
    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    claim_id: OpaqueId


class ProductTaskResumeClaim(ContractModel):
    """Immutable claim baseline and its bounded admission/terminal event pair."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    claim_id: OpaqueId
    runtime_id: OpaqueId
    generation: PositiveRevision
    sequence: _Sequence
    baseline: ProductTaskResumeBaseline
    baseline_sha256: _Digest
    recorded_at: AwareUtcTimestamp
    events: tuple[ProductTaskResumeClaimEvent, ...] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def validate_claim(self) -> ProductTaskResumeClaim:
        if self.baseline.run_scope is not None and (
            self.baseline.run_scope.project_id != self.project_id
            or self.baseline.run_scope.task_id != self.task_id
        ):
            raise ValueError("claim baseline Run belongs to another Project or Task")
        baseline_json = json.dumps(
            self.baseline.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        if hashlib.sha256(baseline_json.encode("ascii")).hexdigest() != self.baseline_sha256:
            raise ValueError("claim baseline digest does not match its facts")
        if tuple(sorted(item.sequence for item in self.events)) != tuple(
            item.sequence for item in self.events
        ):
            raise ValueError("claim events must be ordered by global sequence")
        if any(
            (item.project_id, item.task_id, item.client_request_id, item.claim_id)
            != (self.project_id, self.task_id, self.client_request_id, self.claim_id)
            for item in self.events
        ):
            raise ValueError("claim event identity does not match its claim")
        admitted = self.events[0].event_kind == "ADMITTED"
        recovery_delivery = (
            len(self.events) == 1
            and self.events[0].event_kind == "DELIVERED"
            and self.events[0].outcome == "RECOVERY_PARKED"
        )
        if (not admitted and not recovery_delivery) or self.events[
            0
        ].recorded_at != self.recorded_at:
            raise ValueError("claim must begin with its exact admission or recovery delivery")
        if recovery_delivery and (
            self.events[0].task_revision != self.baseline.task_revision
            or self.events[0].run_scope != self.baseline.run_scope
            or self.events[0].run_revision != self.baseline.run_revision
            or self.events[0].evidence_sha256 is None
        ):
            raise ValueError("recovery delivery does not match its retained baseline")
        if len(self.events) == 2 and (not admitted or self.events[1].event_kind == "ADMITTED"):
            raise ValueError("claim cannot contain multiple ADMITTED events")
        if len(self.events) == 2 and self.events[1].recorded_at < self.events[0].recorded_at:
            raise ValueError("claim event time cannot move backward")
        if any(item.sequence < self.events[0].sequence for item in self.events[1:]):
            raise ValueError("claim event sequence cannot move backward")
        if any(
            item.run_scope is not None
            and (
                item.run_scope.project_id != self.project_id
                or item.run_scope.task_id != self.task_id
            )
            for item in self.events
        ):
            raise ValueError("claim event Run belongs to another Project or Task")
        return self

    @property
    def latest_event_kind(self) -> ProductTaskResumeClaimEventKind:
        return self.events[-1].event_kind


class ProductTaskResumeReceipt(ContractModel):
    """Stable request identity and current delivery projection."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    sequence: _Sequence
    request_sha256: _Digest
    recorded_at: AwareUtcTimestamp
    delivery_state: ProductTaskResumeRequestState
    latest_claim_id: OpaqueId | None = None
    latest_claim_event_kind: ProductTaskResumeClaimEventKind | None = None

    @model_validator(mode="after")
    def validate_receipt(self) -> ProductTaskResumeReceipt:
        if (self.latest_claim_id is None) != (self.latest_claim_event_kind is None):
            raise ValueError("latest claim identity and event kind must be retained together")
        if self.delivery_state == "QUEUED" and self.latest_claim_event_kind in {
            "DELIVERED",
            "UNRESOLVED",
        }:
            raise ValueError("terminal claim event conflicts with queued request state")
        if self.delivery_state == "DELIVERED" and self.latest_claim_event_kind != "DELIVERED":
            raise ValueError("delivered request requires a DELIVERED claim event")
        if self.delivery_state == "UNRESOLVED" and self.latest_claim_event_kind != "UNRESOLVED":
            raise ValueError("unresolved request requires an UNRESOLVED claim event")
        return self


class StoredProductTaskResumeRequest(ContractModel):
    """Normalized immutable request and its current delivery receipt."""

    request: ProductTaskResumeRequest
    receipt: ProductTaskResumeReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredProductTaskResumeRequest:
        if (
            self.request.project_id != self.receipt.project_id
            or self.request.task_id != self.receipt.task_id
            or self.request.client_request_id != self.receipt.client_request_id
            or self.request.request_sha256 != self.receipt.request_sha256
        ):
            raise ValueError("stored Product Task resume request and receipt do not agree")
        return self


class ProductTaskResumePageCursor(ContractModel):
    """Project-scoped request position pinned to an acceptance high-water mark."""

    project_id: OpaqueId
    after_sequence: _CursorSequence
    through_sequence: _CursorSequence

    @model_validator(mode="after")
    def validate_range(self) -> ProductTaskResumePageCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("resume request cursor range is invalid")
        return self


class ProductTaskResumePage(ContractModel):
    """Bounded current QUEUED request page for one Project."""

    project_id: OpaqueId
    items: tuple[StoredProductTaskResumeRequest, ...] = Field(max_length=64)
    through_sequence: _CursorSequence
    next_cursor: ProductTaskResumePageCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> ProductTaskResumePage:
        sequences = tuple(item.receipt.sequence for item in self.items)
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("resume request page sequences must be strictly increasing")
        if any(
            item.receipt.project_id != self.project_id
            or item.receipt.delivery_state != "QUEUED"
            or item.receipt.sequence > self.through_sequence
            for item in self.items
        ):
            raise ValueError("resume request page contains an out-of-scope item")
        if self.next_cursor is not None and (
            self.next_cursor.project_id != self.project_id
            or self.next_cursor.through_sequence != self.through_sequence
            or (sequences and self.next_cursor.after_sequence < sequences[-1])
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("resume request cursor does not match the page")
        return self


class ProductTaskResumeClaimPageCursor(ContractModel):
    """Request-scoped claim position pinned to a claim high-water mark."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    after_sequence: _CursorSequence
    through_sequence: _CursorSequence

    @model_validator(mode="after")
    def validate_range(self) -> ProductTaskResumeClaimPageCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("resume claim cursor range is invalid")
        return self


class ProductTaskResumeClaimPage(ContractModel):
    """Bounded claim history page for one exact request identity."""

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    items: tuple[ProductTaskResumeClaim, ...] = Field(max_length=64)
    through_sequence: _CursorSequence
    next_cursor: ProductTaskResumeClaimPageCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> ProductTaskResumeClaimPage:
        sequences = tuple(item.sequence for item in self.items)
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("resume claim page sequences must be strictly increasing")
        if any(
            item.project_id != self.project_id
            or item.task_id != self.task_id
            or item.client_request_id != self.client_request_id
            or item.sequence > self.through_sequence
            for item in self.items
        ):
            raise ValueError("resume claim page contains an out-of-scope item")
        if self.next_cursor is not None and (
            not sequences
            or self.next_cursor.project_id != self.project_id
            or self.next_cursor.task_id != self.task_id
            or self.next_cursor.client_request_id != self.client_request_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != sequences[-1]
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("resume claim cursor does not match the page")
        return self


class ProductTaskResumeStore(Protocol):
    """Synchronous Product-only request and delivery claim store."""

    def register(self, request_json: bytes) -> StoredProductTaskResumeRequest: ...

    def get_by_identity(
        self, project_id: str, task_id: str, client_request_id: str
    ) -> StoredProductTaskResumeRequest | None: ...

    def list_queued(
        self,
        project_id: str,
        *,
        page_size: int = 64,
        after: ProductTaskResumePageCursor | None = None,
    ) -> ProductTaskResumePage: ...

    def admit_claim(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        claim_id: str,
        runtime_id: str,
        generation: int,
        baseline: ProductTaskResumeBaseline,
    ) -> ProductTaskResumeClaim: ...

    def record_recovery_delivery(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        claim_id: str,
        runtime_id: str,
        generation: int,
        baseline: ProductTaskResumeBaseline,
        event: ProductTaskResumeClaimEventDraft,
    ) -> ProductTaskResumeClaim: ...

    def record_claim_event(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        claim_id: str,
        event: ProductTaskResumeClaimEventDraft,
    ) -> ProductTaskResumeClaim: ...

    def get_claim(
        self, project_id: str, task_id: str, client_request_id: str, claim_id: str
    ) -> ProductTaskResumeClaim | None: ...

    def list_claims(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        page_size: int = 64,
        after: ProductTaskResumeClaimPageCursor | None = None,
    ) -> ProductTaskResumeClaimPage: ...


__all__ = [
    "ProductTaskResumeAttemptBaseline",
    "ProductTaskResumeBaseline",
    "ProductTaskResumeClaim",
    "ProductTaskResumeClaimEvent",
    "ProductTaskResumeClaimEventDraft",
    "ProductTaskResumeClaimEventKind",
    "ProductTaskResumeClaimPage",
    "ProductTaskResumeClaimPageCursor",
    "ProductTaskResumeConflict",
    "ProductTaskResumeInvalidInput",
    "ProductTaskResumePage",
    "ProductTaskResumePageCursor",
    "ProductTaskResumeReceipt",
    "ProductTaskResumeRequestState",
    "ProductTaskResumeStore",
    "ProductTaskResumeStoreFull",
    "ResumeClaimEventOutcome",
    "ResumeInvocationObservation",
    "StoredProductTaskResumeRequest",
]
