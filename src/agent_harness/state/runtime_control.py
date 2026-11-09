"""Typed requests and port for the standalone Runtime control journal."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Protocol, cast

from pydantic import (
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    TypeAdapter,
    model_serializer,
    model_validator,
)

from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    ProductResourceDigest,
    ProviderRecoveryCapsuleDigest,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeExecutionBasis,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.state.interfaces import StorageError

MAX_CONTROL_REVISION = 2**63 - 1
MAX_CONTROL_PAYLOAD_BYTES = 65536
MAX_CONTROL_CHAIN = 32


class RegisterCommand(ContractModel):
    operation: Literal["REGISTER_COMMAND"] = "REGISTER_COMMAND"
    command: RuntimeCommand


class ClaimStart(ContractModel):
    operation: Literal["CLAIM_START"] = "CLAIM_START"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity
    process_identity: LocalProcessIdentity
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
    def validate_execution_basis(self) -> ClaimStart:
        if self.execution_basis in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ) and (self.provider_recovery_capsule_digest is None):
            raise ValueError(f"{self.execution_basis} requires a recovery capsule digest")
        return self


class Ready(ContractModel):
    operation: Literal["READY"] = "READY"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity


class FailStart(ContractModel):
    operation: Literal["FAIL_START"] = "FAIL_START"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity
    reason: str = Field(strict=True, min_length=1, max_length=1024)


class BeginStop(ContractModel):
    operation: Literal["BEGIN_STOP"] = "BEGIN_STOP"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity


class ConfirmStop(ContractModel):
    operation: Literal["CONFIRM_STOP"] = "CONFIRM_STOP"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity


class RequireRecovery(ContractModel):
    operation: Literal["REQUIRE_RECOVERY"] = "REQUIRE_RECOVERY"
    owner_identity: RuntimeOwnerIdentity
    reason: str = Field(strict=True, min_length=1, max_length=1024)


class RejectCommand(ContractModel):
    operation: Literal["REJECT_COMMAND"] = "REJECT_COMMAND"
    command_id: OpaqueId
    reason: str = Field(strict=True, min_length=1, max_length=1024)


class ExpireCommand(ContractModel):
    operation: Literal["EXPIRE_COMMAND"] = "EXPIRE_COMMAND"
    command_id: OpaqueId
    owner_identity: RuntimeOwnerIdentity | None = None


class RecoverAbandoned(ContractModel):
    operation: Literal["RECOVER_ABANDONED"] = "RECOVER_ABANDONED"
    expected_owner_identity: RuntimeOwnerIdentity
    observer_process: LocalProcessIdentity
    state: Literal["RECOVERY_REQUIRED", "STOPPED", "FAILED"]
    reason: str = Field(strict=True, min_length=1, max_length=1024)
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
    def validate_execution_basis(self) -> RecoverAbandoned:
        if self.execution_basis in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ) and (self.provider_recovery_capsule_digest is None):
            raise ValueError(f"{self.execution_basis} requires a recovery capsule digest")
        return self


RuntimeControlOperation = Annotated[
    RegisterCommand
    | ClaimStart
    | Ready
    | FailStart
    | BeginStop
    | ConfirmStop
    | RequireRecovery
    | RejectCommand
    | ExpireCommand
    | RecoverAbandoned,
    Field(discriminator="operation"),
]
_OPERATION_ADAPTER: TypeAdapter[RuntimeControlOperation] = TypeAdapter(
    cast(Any, RuntimeControlOperation)
)


class RuntimeControlWriteRequest(ContractModel):
    write_id: OpaqueId
    runtime_id: OpaqueId
    expected_revision: int = Field(strict=True, ge=0, le=MAX_CONTROL_REVISION)
    operation: RuntimeControlOperation


class RuntimeControlHead(ContractModel):
    runtime_id: OpaqueId
    revision: int = Field(strict=True, ge=0, le=MAX_CONTROL_REVISION)
    last_generation: int = Field(strict=True, ge=0, le=MAX_CONTROL_REVISION)
    owner: RuntimeOwnerRecord | None = None
    start_command: RuntimeCommandRecord | None = None
    stop_command: RuntimeCommandRecord | None = None
    recovery_only: bool = Field(default=False, strict=True)


class RuntimeEntityRevisionRef(ContractModel):
    entity_kind: Literal["OWNER", "COMMAND"]
    entity_id: OpaqueId
    revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)


class RuntimeControlCommandRevision(ContractModel):
    storage_revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    record: RuntimeCommandRecord


class RuntimeControlCommandCursor(ContractModel):
    storage_revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    command_id: OpaqueId


class RuntimeControlCommandPage(ContractModel):
    records: tuple[RuntimeControlCommandRevision, ...] = Field(max_length=128)
    next_cursor: RuntimeControlCommandCursor | None = None


class RuntimeControlReceipt(ContractModel):
    write_id: OpaqueId
    runtime_id: OpaqueId
    revision: int = Field(strict=True, ge=1, le=MAX_CONTROL_REVISION)
    operation: Literal[
        "REGISTER_COMMAND",
        "CLAIM_START",
        "READY",
        "FAIL_START",
        "BEGIN_STOP",
        "CONFIRM_STOP",
        "REQUIRE_RECOVERY",
        "REJECT_COMMAND",
        "EXPIRE_COMMAND",
        "RECOVER_ABANDONED",
    ]
    result: Literal["APPLIED", "ALREADY_REGISTERED"]
    committed_at: AwareUtcTimestamp
    owner_ref: RuntimeEntityRevisionRef | None = None
    command_refs: tuple[RuntimeEntityRevisionRef, ...] = ()
    original_registration: RuntimeEntityRevisionRef | None = None

    @model_validator(mode="after")
    def validate_references(self) -> RuntimeControlReceipt:
        if self.result == "ALREADY_REGISTERED":
            if self.original_registration is None or not self.command_refs:
                raise ValueError("ALREADY_REGISTERED receipts require original command references")
        elif self.original_registration is not None:
            raise ValueError("only ALREADY_REGISTERED receipts include an original registration")
        if self.owner_ref is not None and self.owner_ref.entity_kind != "OWNER":
            raise ValueError("owner_ref must identify an OWNER revision")
        if any(ref.entity_kind != "COMMAND" for ref in self.command_refs):
            raise ValueError("command_refs must identify COMMAND revisions")
        if len(set(self.command_refs)) != len(self.command_refs):
            raise ValueError("command_refs must be unique")
        if self.original_registration is not None and (
            self.original_registration.entity_kind != "COMMAND"
        ):
            raise ValueError("original_registration must identify a COMMAND revision")
        return self


class RuntimeControlStoreConflict(StorageError):
    """A stale CAS, changed write identity, or invalid semantic transition."""


class RuntimeControlStore(Protocol):
    def get_head(self) -> RuntimeControlHead: ...

    def get_command(self, command_id: str) -> RuntimeCommandRecord | None: ...

    def get_command_revision(
        self, command_id: str, revision: int
    ) -> RuntimeCommandRecord | None: ...

    def get_owner_revision(self, generation: int, revision: int) -> RuntimeOwnerRecord | None: ...

    def get_receipt(self, write_id: str) -> RuntimeControlReceipt | None: ...

    def list_commands(
        self, *, after: RuntimeControlCommandCursor | None = None, limit: int = 64
    ) -> RuntimeControlCommandPage: ...

    def apply(self, request: RuntimeControlWriteRequest) -> RuntimeControlReceipt: ...


def validate_runtime_control_request(value: object) -> RuntimeControlWriteRequest:
    data = value.model_dump() if isinstance(value, RuntimeControlWriteRequest) else value
    return RuntimeControlWriteRequest.model_validate(data)


def validate_runtime_control_operation(value: object) -> RuntimeControlOperation:
    data = value.model_dump() if isinstance(value, ContractModel) else value
    return _OPERATION_ADAPTER.validate_python(data)


__all__ = [
    "BeginStop",
    "ClaimStart",
    "ConfirmStop",
    "ExpireCommand",
    "FailStart",
    "MAX_CONTROL_CHAIN",
    "MAX_CONTROL_PAYLOAD_BYTES",
    "MAX_CONTROL_REVISION",
    "Ready",
    "RecoverAbandoned",
    "RejectCommand",
    "RegisterCommand",
    "RequireRecovery",
    "RuntimeControlHead",
    "RuntimeControlCommandPage",
    "RuntimeControlCommandCursor",
    "RuntimeControlCommandRevision",
    "RuntimeControlReceipt",
    "RuntimeControlStore",
    "RuntimeControlStoreConflict",
    "RuntimeControlWriteRequest",
    "RuntimeControlOperation",
    "RuntimeEntityRevisionRef",
    "validate_runtime_control_operation",
    "validate_runtime_control_request",
]
