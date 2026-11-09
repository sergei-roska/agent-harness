"""Pure Runtime owner and START/STOP command data contracts."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Annotated, Literal, cast

from pydantic import (
    AfterValidator,
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    OpaqueId,
)

MAX_RUNTIME_GENERATION = 2**63 - 1
MAX_RUNTIME_COMMAND_SECONDS = 86400


def _require_reason(value: str) -> str:
    if not value.strip():
        raise ValueError("reason must not be blank")
    return value


def _require_canonical_boot_id(value: str) -> str:
    try:
        parsed = uuid.UUID(value)
    except ValueError as error:
        raise ValueError("boot_id must be a canonical lowercase UUID") from error
    if str(parsed) != value:
        raise ValueError("boot_id must be a canonical lowercase UUID")
    return value


RuntimeGeneration = Annotated[int, Field(strict=True, ge=0, le=MAX_RUNTIME_GENERATION)]
RuntimeOwnerToken = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
RuntimeState = Literal[
    "STARTING",
    "RUNNING",
    "STOPPING",
    "RECOVERY_REQUIRED",
    "STOPPED",
    "FAILED",
]
RuntimeCommandOperation = Literal["START", "STOP"]
RuntimeCommandOutcome = Literal["PENDING", "SUCCEEDED", "REJECTED", "FAILED", "UNKNOWN"]
RuntimeExecutionBasis = Literal[
    "FIXED_FAKE_V1",
    "CODEX_PROCESS_BOUND_V1",
    "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
]
RuntimeReason = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=1024),
    AfterValidator(_require_reason),
]
ProductResourceDigest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
ProviderRecoveryCapsuleDigest = Annotated[
    str,
    StringConstraints(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]

_PositiveRuntimeGeneration = Annotated[int, Field(strict=True, ge=1, le=MAX_RUNTIME_GENERATION)]
_ProcessId = Annotated[int, Field(strict=True, ge=1, le=2**31 - 1)]
_ProcessStartTimeTicks = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
_BootId = Annotated[
    str,
    StringConstraints(strict=True, pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$"),
    AfterValidator(_require_canonical_boot_id),
]


class LocalProcessIdentity(ContractModel):
    """Explicit Linux process identity observations; not a process capability."""

    boot_id: _BootId
    pid: _ProcessId
    start_time_ticks: _ProcessStartTimeTicks


class RuntimeOwnerIdentity(ContractModel):
    """Harness Runtime and owner-generation identity claimed by a record."""

    runtime_id: OpaqueId
    generation: _PositiveRuntimeGeneration
    owner_token: RuntimeOwnerToken


class RuntimeOwnerRecord(ContractModel):
    """Immutable owner observation with bounded lifecycle chronology."""

    identity: RuntimeOwnerIdentity
    process: LocalProcessIdentity
    state: RuntimeState
    created_at: AwareUtcTimestamp
    updated_at: AwareUtcTimestamp
    finished_at: AwareUtcTimestamp | None = None
    reason: RuntimeReason | None = None
    resource_digest: ProductResourceDigest | None = None
    provider_recovery_capsule_digest: ProviderRecoveryCapsuleDigest | None = None
    execution_basis: RuntimeExecutionBasis | None = None

    @model_serializer(mode="wrap")
    def omit_absent_resource_digest(
        self,
        handler: SerializerFunctionWrapHandler,
        _info: SerializationInfo,
    ) -> dict[str, object]:
        value = cast(dict[str, object], handler(self))
        if self.resource_digest is None:
            value.pop("resource_digest", None)
        if self.provider_recovery_capsule_digest is None:
            value.pop("provider_recovery_capsule_digest", None)
        if self.execution_basis is None:
            value.pop("execution_basis", None)
        return value

    @model_validator(mode="after")
    def validate_lifecycle(self) -> RuntimeOwnerRecord:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        if self.state in ("STOPPED", "FAILED"):
            if self.finished_at is None:
                raise ValueError("terminal owner states require finished_at")
            if not self.created_at <= self.finished_at <= self.updated_at:
                raise ValueError("finished_at must be between created_at and updated_at")
        elif self.finished_at is not None:
            raise ValueError("nonterminal owner states must not have finished_at")
        if self.state in ("FAILED", "RECOVERY_REQUIRED") and self.reason is None:
            raise ValueError("FAILED and RECOVERY_REQUIRED owner states require reason")
        if self.execution_basis in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ) and (self.provider_recovery_capsule_digest is None):
            raise ValueError("CODEX_PROCESS_BOUND_V1 owners require a recovery capsule digest")
        return self


class RuntimeCommand(ContractModel):
    """Immutable START or STOP request with a bounded historical deadline."""

    command_id: OpaqueId
    runtime_id: OpaqueId
    actor_ref: OpaqueId
    operation: RuntimeCommandOperation
    target_generation: RuntimeGeneration
    requested_at: AwareUtcTimestamp
    deadline: AwareUtcTimestamp
    execution_basis: RuntimeExecutionBasis | None = None

    @model_serializer(mode="wrap")
    def omit_absent_execution_basis(
        self,
        handler: SerializerFunctionWrapHandler,
        _info: SerializationInfo,
    ) -> dict[str, object]:
        value = cast(dict[str, object], handler(self))
        if self.execution_basis is None:
            value.pop("execution_basis", None)
        return value

    @model_validator(mode="after")
    def validate_request(self) -> RuntimeCommand:
        if self.operation == "STOP" and self.execution_basis is not None:
            raise ValueError("STOP commands must not include an execution basis")
        if self.operation == "STOP" and self.target_generation == 0:
            raise ValueError("STOP requires a positive target_generation")
        if self.operation == "START" and self.target_generation == MAX_RUNTIME_GENERATION:
            raise ValueError("START target_generation must leave room for the next generation")
        duration = self.deadline - self.requested_at
        if duration <= timedelta(0):
            raise ValueError("deadline must follow requested_at")
        if duration > timedelta(seconds=MAX_RUNTIME_COMMAND_SECONDS):
            raise ValueError("deadline must be no more than 86400 seconds after requested_at")
        return self


class RuntimeCommandRecord(ContractModel):
    """Immutable command outcome observation; it does not prove an operation occurred."""

    command: RuntimeCommand
    outcome: RuntimeCommandOutcome
    acknowledged_by: RuntimeOwnerIdentity | None = None
    runtime_state: RuntimeState | None = None
    acknowledged_at: AwareUtcTimestamp | None = None
    reason: RuntimeReason | None = None

    @model_validator(mode="after")
    def validate_acknowledgment(self) -> RuntimeCommandRecord:
        identity = self.acknowledged_by
        state = self.runtime_state
        acknowledged_at = self.acknowledged_at
        if self.outcome == "PENDING":
            if any(item is not None for item in (identity, state, acknowledged_at, self.reason)):
                raise ValueError("PENDING records must not include decision fields")
            return self

        if acknowledged_at is None:
            raise ValueError("nonpending records require acknowledged_at")
        if acknowledged_at < self.command.requested_at:
            raise ValueError("acknowledged_at must not precede requested_at")
        if self.outcome in ("REJECTED", "FAILED", "UNKNOWN") and self.reason is None:
            raise ValueError("REJECTED, FAILED and UNKNOWN records require reason")
        if (identity is None) != (state is None):
            raise ValueError("acknowledged_by and runtime_state must appear together")

        if self.outcome == "REJECTED":
            if identity is not None:
                raise ValueError("REJECTED records must not claim an owner acknowledgment")
            return self

        if identity is not None:
            expected_generation = (
                self.command.target_generation + 1
                if self.command.operation == "START"
                else self.command.target_generation
            )
            if identity.runtime_id != self.command.runtime_id:
                raise ValueError("acknowledged owner must belong to the command Runtime")
            if identity.generation != expected_generation:
                raise ValueError("acknowledged owner generation does not match the command")

        successful_state: RuntimeState = (
            "RUNNING" if self.command.operation == "START" else "STOPPED"
        )
        if self.outcome == "SUCCEEDED":
            if identity is None or state is None:
                raise ValueError("SUCCEEDED records require owner identity and runtime_state")
            if state != successful_state:
                raise ValueError("SUCCEEDED runtime_state does not match the command operation")
        elif state == successful_state:
            raise ValueError("FAILED or UNKNOWN must not claim the successful operation state")
        return self


__all__ = [
    "LocalProcessIdentity",
    "RuntimeCommand",
    "RuntimeCommandOperation",
    "RuntimeCommandOutcome",
    "RuntimeCommandRecord",
    "RuntimeGeneration",
    "RuntimeOwnerIdentity",
    "RuntimeOwnerRecord",
    "ProductResourceDigest",
    "ProviderRecoveryCapsuleDigest",
    "RuntimeExecutionBasis",
    "RuntimeOwnerToken",
    "RuntimeState",
]
