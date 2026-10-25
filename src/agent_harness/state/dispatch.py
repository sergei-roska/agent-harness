"""Pure immutable data contract for a fixture dispatch intent."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Protocol

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.state.interfaces import StorageError
from agent_harness.state.submissions import FixtureSubmissionReceipt

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_ControlRevision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_PreparedProjectRevision = Annotated[int, Field(strict=True, ge=1, le=64)]
_RelativeTaskRoot = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=128)]


def _require_fixture_true(value: object) -> Literal[True]:
    if type(value) is not bool or value is not True:
        raise ValueError("test_only must be the boolean true")
    return True


def _expected_relative_task_root(receipt: FixtureSubmissionReceipt) -> str:
    mapping = {
        "mapping_version": 1,
        "runtime_id": receipt.runtime_id,
        "project_id": receipt.scope.project_id,
        "task_id": receipt.scope.task_id,
    }
    encoded = json.dumps(
        mapping,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    key = hashlib.sha256(encoded).hexdigest()
    return f"fixture-tasks-v1/{key}"


_StrictFixtureFlag = Annotated[Literal[True], BeforeValidator(_require_fixture_true)]


class FixtureDispatchIntent(ContractModel):
    """Validated claim data for a future fixture dispatch; not execution authority."""

    test_only: _StrictFixtureFlag
    intent_id: OpaqueId
    submission_receipt: FixtureSubmissionReceipt
    owner_identity: RuntimeOwnerIdentity
    control_revision: _ControlRevision
    start_command_id: OpaqueId
    requested_at: AwareUtcTimestamp
    spec_sha256: _Digest
    history_sha256: _Digest
    prepared_project_revision: _PreparedProjectRevision
    snapshot_id: OpaqueId
    relative_task_root: _RelativeTaskRoot

    @model_validator(mode="after")
    def validate_claims(self) -> FixtureDispatchIntent:
        if self.owner_identity.runtime_id != self.submission_receipt.runtime_id:
            raise ValueError("owner Runtime does not match submission receipt")
        if self.relative_task_root != _expected_relative_task_root(self.submission_receipt):
            raise ValueError("relative Task root does not match submission receipt scope")
        return self

    @property
    def intent_sha256(self) -> str:
        """Return the digest of the complete normalized intent data."""
        payload = json.dumps(
            self.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(payload).hexdigest()


_Sequence = Annotated[int, Field(strict=True, ge=1, le=1024)]
_Watermark = Annotated[int, Field(strict=True, ge=0, le=1024)]


class DispatchIntentInvalidInput(StorageError):
    """A caller supplied an invalid dispatch-intent argument."""


class DispatchIntentConflict(StorageError):
    """An immutable intent identity or scope is already occupied."""


class DispatchIntentStoreFull(StorageError):
    """The fixed-capacity dispatch-intent store is full."""


class FixtureDispatchIntentReceipt(ContractModel):
    runtime_id: OpaqueId
    intent_id: OpaqueId
    submission_id: OpaqueId
    scope: RunScope
    intent_sha256: _Digest
    sequence: _Sequence
    recorded_at: AwareUtcTimestamp


class StoredFixtureDispatchIntent(ContractModel):
    intent: FixtureDispatchIntent
    receipt: FixtureDispatchIntentReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredFixtureDispatchIntent:
        if (
            self.intent.owner_identity.runtime_id != self.receipt.runtime_id
            or self.intent.intent_id != self.receipt.intent_id
            or self.intent.submission_receipt.submission_id != self.receipt.submission_id
            or self.intent.submission_receipt.scope != self.receipt.scope
            or self.intent.intent_sha256 != self.receipt.intent_sha256
        ):
            raise ValueError("stored intent and receipt do not agree")
        return self


class FixtureDispatchIntentSummary(ContractModel):
    receipt: FixtureDispatchIntentReceipt
    owner_generation: int = Field(strict=True, ge=1, le=2**63 - 1)
    requested_at: AwareUtcTimestamp
    spec_sha256: _Digest
    history_sha256: _Digest


class FixtureDispatchIntentCursor(ContractModel):
    runtime_id: OpaqueId
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> FixtureDispatchIntentCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("cursor sequence range is invalid")
        return self


class FixtureDispatchIntentPage(ContractModel):
    runtime_id: OpaqueId
    summaries: tuple[FixtureDispatchIntentSummary, ...] = Field(max_length=64)
    through_sequence: _Watermark
    next_cursor: FixtureDispatchIntentCursor | None

    @model_validator(mode="after")
    def validate_page(self) -> FixtureDispatchIntentPage:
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


class FixtureDispatchIntentStore(Protocol):
    def register(self, intent: FixtureDispatchIntent) -> StoredFixtureDispatchIntent: ...

    def get_intent(self, intent_id: str) -> StoredFixtureDispatchIntent | None: ...

    def get_submission_intent(self, submission_id: str) -> StoredFixtureDispatchIntent | None: ...

    def list_intents(
        self, *, limit: int = 64, cursor: FixtureDispatchIntentCursor | None = None
    ) -> FixtureDispatchIntentPage: ...


__all__ = [
    "DispatchIntentConflict",
    "DispatchIntentInvalidInput",
    "DispatchIntentStoreFull",
    "FixtureDispatchIntent",
    "FixtureDispatchIntentCursor",
    "FixtureDispatchIntentPage",
    "FixtureDispatchIntentReceipt",
    "FixtureDispatchIntentStore",
    "FixtureDispatchIntentSummary",
    "StoredFixtureDispatchIntent",
]
