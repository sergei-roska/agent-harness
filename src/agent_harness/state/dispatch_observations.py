"""Pure caller-reported fixture dispatch observation contracts."""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal, Protocol

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.state.dispatch import (
    FixtureDispatchIntentReceipt,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.interfaces import StorageError

_Digest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
_Revision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_Sequence = Annotated[int, Field(strict=True, ge=1, le=1024)]
_Watermark = Annotated[int, Field(strict=True, ge=0, le=1024)]
_ObservationStatus = Literal[
    "CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"
]
_TaskState = Literal["COMPLETED", "FAILED", "CANCELLED"]


def _require_fixture_true(value: object) -> Literal[True]:
    if type(value) is not bool or value is not True:
        raise ValueError("test_only must be the boolean true")
    return True


_StrictFixtureFlag = Annotated[Literal[True], BeforeValidator(_require_fixture_true)]


def _canonical(model: object) -> str:
    return json.dumps(
        model.model_dump(mode="json", warnings=False),  # type: ignore[attr-defined]
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


class FixtureRunnerObservationClaim(ContractModel):
    """A caller-reported return matching the fixture runner's JSON shape."""

    spec_digest: _Digest
    status: _ObservationStatus
    task_state: _TaskState | None = None
    task_storage_revision: _Revision | None = None
    run_storage_revision: _Revision | None = None

    @model_validator(mode="after")
    def validate_return_shape(self) -> FixtureRunnerObservationClaim:
        revisions = (self.task_storage_revision, self.run_storage_revision)
        if self.status == "BUSY":
            if self.task_state is not None or any(value is not None for value in revisions):
                raise ValueError("BUSY observations carry no store facts")
        elif any(value is None for value in revisions):
            raise ValueError("runner observation requires Task and Run revisions")
        if (self.status == "CLOSED") != (self.task_state is not None):
            raise ValueError("only CLOSED observations carry a terminal Task state")
        return self


class FixtureDispatchObservation(ContractModel):
    """An immutable claim about a previous fixture runner invocation."""

    test_only: _StrictFixtureFlag
    observation_id: OpaqueId
    original: StoredFixtureDispatchIntent
    observer_identity: RuntimeOwnerIdentity
    control_revision: _Revision
    start_command_id: OpaqueId
    observed_at: AwareUtcTimestamp
    runner_observation: FixtureRunnerObservationClaim

    @model_validator(mode="after")
    def validate_claims(self) -> FixtureDispatchObservation:
        if self.observer_identity.runtime_id != self.original.receipt.runtime_id:
            raise ValueError("observer Runtime does not match the original intent")
        if self.runner_observation.spec_digest != self.original.intent.spec_sha256:
            raise ValueError("runner observation spec does not match the original intent")
        return self

    @property
    def observation_sha256(self) -> str:
        return hashlib.sha256(_canonical(self).encode("ascii")).hexdigest()

    @property
    def original_sha256(self) -> str:
        return hashlib.sha256(_canonical(self.original).encode("ascii")).hexdigest()


class DispatchObservationInvalidInput(StorageError):
    """A caller supplied an invalid observation argument."""


class DispatchObservationConflict(StorageError):
    """An immutable observation identity or original binding conflicts."""


class DispatchObservationStoreFull(StorageError):
    """An observation capacity bound has been reached."""


class FixtureDispatchObservationReceipt(ContractModel):
    runtime_id: OpaqueId
    observation_id: OpaqueId
    intent_receipt: FixtureDispatchIntentReceipt
    observation_sha256: _Digest
    sequence: _Sequence
    recorded_at: AwareUtcTimestamp

    @model_validator(mode="after")
    def validate_runtime(self) -> FixtureDispatchObservationReceipt:
        if self.runtime_id != self.intent_receipt.runtime_id:
            raise ValueError("observation Runtime does not match its intent receipt")
        return self


class StoredFixtureDispatchObservation(ContractModel):
    observation: FixtureDispatchObservation
    receipt: FixtureDispatchObservationReceipt

    @model_validator(mode="after")
    def validate_link(self) -> StoredFixtureDispatchObservation:
        if (
            self.observation.original.receipt != self.receipt.intent_receipt
            or self.observation.original.receipt.runtime_id != self.receipt.runtime_id
            or self.observation.observation_id != self.receipt.observation_id
            or self.observation.observation_sha256 != self.receipt.observation_sha256
        ):
            raise ValueError("stored observation and receipt do not agree")
        return self


class FixtureDispatchObservationSummary(ContractModel):
    receipt: FixtureDispatchObservationReceipt
    observer_generation: _Revision
    observed_at: AwareUtcTimestamp
    runner_observation: FixtureRunnerObservationClaim


class FixtureDispatchObservationCursor(ContractModel):
    runtime_id: OpaqueId
    intent_id: OpaqueId | None
    after_sequence: _Watermark
    through_sequence: _Watermark

    @model_validator(mode="after")
    def validate_range(self) -> FixtureDispatchObservationCursor:
        if self.after_sequence > self.through_sequence:
            raise ValueError("cursor sequence range is invalid")
        return self


class FixtureDispatchObservationPage(ContractModel):
    runtime_id: OpaqueId
    intent_id: OpaqueId | None
    summaries: tuple[FixtureDispatchObservationSummary, ...] = Field(max_length=64)
    through_sequence: _Watermark
    next_cursor: FixtureDispatchObservationCursor | None

    @model_validator(mode="after")
    def validate_page(self) -> FixtureDispatchObservationPage:
        sequences = tuple(item.receipt.sequence for item in self.summaries)
        if any(sequence > self.through_sequence for sequence in sequences):
            raise ValueError("page contains a sequence above its watermark")
        if sequences != tuple(sorted(set(sequences))):
            raise ValueError("page sequences must be strictly increasing")
        if any(item.receipt.runtime_id != self.runtime_id for item in self.summaries):
            raise ValueError("page summary Runtime does not match")
        if self.intent_id is not None and any(
            item.receipt.intent_receipt.intent_id != self.intent_id for item in self.summaries
        ):
            raise ValueError("page summary intent does not match its filter")
        if self.next_cursor is not None and (
            not sequences
            or self.next_cursor.runtime_id != self.runtime_id
            or self.next_cursor.intent_id != self.intent_id
            or self.next_cursor.through_sequence != self.through_sequence
            or self.next_cursor.after_sequence != sequences[-1]
            or self.next_cursor.after_sequence >= self.through_sequence
        ):
            raise ValueError("page cursor does not match the page")
        return self


class FixtureDispatchObservationStore(Protocol):
    def register(
        self, observation: FixtureDispatchObservation
    ) -> StoredFixtureDispatchObservation: ...

    def get_observation(self, observation_id: str) -> StoredFixtureDispatchObservation | None: ...

    def list_observations(
        self,
        *,
        intent_id: str | None = None,
        limit: int = 64,
        cursor: FixtureDispatchObservationCursor | None = None,
    ) -> FixtureDispatchObservationPage: ...


__all__ = [
    "DispatchObservationConflict",
    "DispatchObservationInvalidInput",
    "DispatchObservationStoreFull",
    "FixtureDispatchObservation",
    "FixtureDispatchObservationCursor",
    "FixtureDispatchObservationPage",
    "FixtureDispatchObservationReceipt",
    "FixtureDispatchObservationStore",
    "FixtureDispatchObservationSummary",
    "FixtureRunnerObservationClaim",
    "StoredFixtureDispatchObservation",
]
