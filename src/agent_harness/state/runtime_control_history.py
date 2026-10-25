"""Historical Runtime control facts at an exact global revision."""

from __future__ import annotations

from typing import Protocol

from pydantic import Field, model_validator

from agent_harness.contracts.common import ContractModel, OpaqueId
from agent_harness.contracts.runtime import RuntimeOwnerRecord
from agent_harness.state.runtime_control import (
    MAX_CONTROL_REVISION,
    RuntimeControlCommandRevision,
    RuntimeControlReceipt,
)


class RuntimeControlOwnerRevision(ContractModel):
    storage_revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    record: RuntimeOwnerRecord


class RuntimeControlHistoryObservation(ContractModel):
    runtime_id: OpaqueId
    revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    owner_generation: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    command_id: OpaqueId
    receipt: RuntimeControlReceipt
    owner: RuntimeControlOwnerRevision | None = None
    command: RuntimeControlCommandRevision | None = None

    @model_validator(mode="after")
    def validate_linkage(self) -> RuntimeControlHistoryObservation:
        if self.receipt.runtime_id != self.runtime_id or self.receipt.revision != self.revision:
            raise ValueError("history receipt does not match the observation")
        if self.owner is not None and (
            self.owner.storage_revision > self.revision
            or self.owner.record.identity.runtime_id != self.runtime_id
            or self.owner.record.identity.generation != self.owner_generation
        ):
            raise ValueError("history owner does not match the observation")
        if self.command is not None and (
            self.command.storage_revision > self.revision
            or self.command.record.command.runtime_id != self.runtime_id
            or self.command.record.command.command_id != self.command_id
        ):
            raise ValueError("history command does not match the observation")
        return self


class RuntimeControlHistoryStore(Protocol):
    def get_history_at(
        self, revision: int, *, owner_generation: int, command_id: str
    ) -> RuntimeControlHistoryObservation | None: ...


__all__ = [
    "RuntimeControlHistoryObservation",
    "RuntimeControlHistoryStore",
    "RuntimeControlOwnerRevision",
]
