"""Bounded local JSON operator for the accepted control service facade."""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, NoReturn

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from agent_harness.contracts import (
    AwareUtcTimestamp,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
)
from agent_harness.contracts.common import ContractModel, OpaqueId
from agent_harness.contracts.configuration import ContentHash
from agent_harness.contracts.execution import ReconciliationReason
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.control_plane.codex_profile_operations import CodexProfileOperationRefused
from agent_harness.control_plane.local_service import (
    LocalControlService,
    LocalControlServiceInvalidInput,
    LocalControlServicePathError,
)
from agent_harness.control_plane.product_catalog_operator_service import (
    ProductProviderSettingsMissing,
    ProductProviderSettingsRefused,
    ProductRepositoryService,
    ProductRepositoryServiceError,
    ProductRepositoryServiceInvalidInput,
    ProductRepositoryServicePathError,
    ProductSnapshotMissingProject,
)
from agent_harness.core.product_snapshot import ProductSnapshotError
from agent_harness.runtime.empty_owner import (
    EmptyOwnerInvalidInput,
    EmptyOwnerPathError,
    EmptyOwnerSpawnError,
    EmptyOwnerStorageError,
)
from agent_harness.runtime.product_attempt_reconciliation import (
    ProductAttemptReconciliationError,
    reconcile_product_attempt,
)
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessController,
    ProductRuntimeProcessControllerError,
    ProductRuntimeProcessControllerInvalidInput,
)
from agent_harness.runtime.product_resources import ProductRuntimeManifest
from agent_harness.state.interfaces import (
    ProjectRevisionConflict,
    ProjectRevisionMissing,
    SnapshotConflict,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_catalog import (
    CatalogAgent,
    CatalogEnablementRefused,
    CatalogProfile,
    CatalogReferenceError,
    DefinitionTestOnlyRefused,
    ProductCatalogConflict,
    ProfileNotEnabled,
    ProjectRepositoryRecord,
    RoleNotApproved,
)

_MAX_INPUT = 1_048_576
_MAX_OUTPUT = 8_388_608
_OPERATIONS = (
    "project-save",
    "project-read",
    "project-latest",
    "snapshot-save",
    "snapshot-read",
    "runtime-start",
    "runtime-stop",
    "runtime-inspect",
    "product-runtime-start",
    "product-runtime-stop",
    "product-runtime-inspect",
    "product-runtime-provision",
    "product-repository-save",
    "product-repository-read",
    "product-profile-stage",
    "product-profile-read",
    "product-profile-enable",
    "product-provider-settings-save",
    "product-provider-settings-read",
    "product-provider-policy-add",
    "product-agent-save",
    "product-preparation-status",
    "product-manifest-save",
    "product-manifest-read",
    "product-snapshot-build",
    "product-snapshot-read",
    "product-attempt-reconcile",
)
_ID = TypeAdapter(OpaqueId)


class _ProjectSave(ContractModel):
    project: ProjectDefinition
    expected_previous_revision: int | None = Field(strict=True, ge=1)


class _ProjectRead(ContractModel):
    project_id: OpaqueId
    revision: int = Field(strict=True, ge=1)


class _ProjectLatest(ContractModel):
    project_id: OpaqueId


class _SnapshotSave(ContractModel):
    snapshot: ConfigurationSnapshot


class _SnapshotRead(ContractModel):
    project_id: OpaqueId
    snapshot_id: OpaqueId


class _RuntimeCommandRequest(ContractModel):
    command: RuntimeCommand


class _ProductAttemptReconcileRequest(ContractModel):
    project_id: OpaqueId
    task_id: OpaqueId
    run_id: OpaqueId
    attempt_id: OpaqueId
    reason: ReconciliationReason


class _ProductRepositorySave(ContractModel):
    repository: ProjectRepositoryRecord
    expected_settings_revision: int | None = Field(strict=True, ge=1)


class _ProductRepositoryRead(ContractModel):
    project_id: OpaqueId


class _ProductProfileStage(ContractModel):
    profile: CatalogProfile
    expected_settings_revision: int | None = Field(strict=True, ge=1)


class _ProductProfileRead(ContractModel):
    profile_id: OpaqueId


class _ProductProfileEnable(ContractModel):
    profile_id: OpaqueId


class _ProductProviderSettingsSave(ContractModel):
    settings: dict[str, Any]


class _ProductProviderPolicyAdd(ContractModel):
    policy: dict[str, Any]
    expected_settings_sha256: ContentHash


class _ProductAgentSave(ContractModel):
    agent: CatalogAgent
    expected_previous_revision: int | None = Field(strict=True, ge=1)


class _ProductPreparationStatus(ContractModel):
    project_id: OpaqueId
    profile_ids: tuple[OpaqueId, ...] = Field(default=(), max_length=16)

    @model_validator(mode="after")
    def validate_profile_ids(self) -> _ProductPreparationStatus:
        if len(self.profile_ids) != len(set(self.profile_ids)):
            raise ValueError("profile_ids must be unique")
        return self


class _ProductManifestSave(ContractModel):
    manifest: ProductRuntimeManifest


class _ProductSnapshotBuild(ContractModel):
    project_id: OpaqueId
    agent_ids: tuple[OpaqueId, ...] = Field(min_length=1, max_length=64)
    global_instructions: GlobalInstructionBundle
    snapshot_id: OpaqueId
    created_at: AwareUtcTimestamp
    expected_developer_tool_policy_sha256: ContentHash | None = None

    @model_validator(mode="after")
    def validate_agent_ids(self) -> _ProductSnapshotBuild:
        if len(self.agent_ids) != len(set(self.agent_ids)):
            raise ValueError("agent_ids must be unique")
        return self


class _ProductSnapshotRead(ContractModel):
    project_id: OpaqueId
    snapshot_id: OpaqueId


class _ArgumentFailure(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise _ArgumentFailure


def _parser() -> _Parser:
    parser = _Parser(prog="python -m agent_harness.control_plane.operator", allow_abbrev=False)
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--runtime-id", required=True)
    parser.add_argument("operation", choices=_OPERATIONS)
    parser.add_argument("--input", action="append")
    parser.add_argument(
        "--live-codex",
        action="store_true",
        help="explicitly select the pinned live Codex Product composition for Product START",
    )
    return parser


def _depth_check(text: str) -> None:
    depth = 0
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
        elif character == '"':
            in_string = True
        elif character in "[{":
            depth += 1
            if depth > 64:
                raise ValueError
        elif character in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError
    if in_string or depth != 0:
        raise ValueError


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    del value
    raise ValueError


def _read_input(source: str) -> dict[str, Any]:
    if source == "-":
        try:
            raw = sys.stdin.buffer.read(_MAX_INPUT + 1)
        except OSError as error:
            raise _InputError("INPUT_IO") from error
    else:
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW
        descriptor = -1
        try:
            descriptor = os.open(source, flags)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise _InputError("INPUT_IO")
            with os.fdopen(descriptor, "rb", closefd=True) as stream:
                descriptor = -1
                raw = stream.read(_MAX_INPUT + 1)
        except _InputError:
            raise
        except OSError as error:
            raise _InputError("INPUT_IO") from error
        finally:
            if descriptor >= 0:
                try:
                    os.close(descriptor)
                except OSError as error:
                    raise _InputError("INPUT_IO") from error
    if len(raw) > _MAX_INPUT:
        raise _InputError("INPUT_IO")
    try:
        text = raw.decode("utf-8", errors="strict")
        if text.startswith("\ufeff"):
            raise ValueError
        _depth_check(text)
        value = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as error:
        raise _InputError("INVALID_REQUEST") from error
    if not isinstance(value, dict):
        raise _InputError("INVALID_REQUEST")
    return value


class _InputError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


def _validated_request(operation: str, raw: dict[str, Any], runtime_id: str) -> ContractModel:
    request_types: dict[str, type[ContractModel]] = {
        "project-save": _ProjectSave,
        "project-read": _ProjectRead,
        "project-latest": _ProjectLatest,
        "snapshot-save": _SnapshotSave,
        "snapshot-read": _SnapshotRead,
        "runtime-start": _RuntimeCommandRequest,
        "runtime-stop": _RuntimeCommandRequest,
        "product-runtime-start": _RuntimeCommandRequest,
        "product-runtime-stop": _RuntimeCommandRequest,
        "product-attempt-reconcile": _ProductAttemptReconcileRequest,
        "product-repository-save": _ProductRepositorySave,
        "product-repository-read": _ProductRepositoryRead,
        "product-profile-stage": _ProductProfileStage,
        "product-profile-read": _ProductProfileRead,
        "product-profile-enable": _ProductProfileEnable,
        "product-provider-settings-save": _ProductProviderSettingsSave,
        "product-provider-policy-add": _ProductProviderPolicyAdd,
        "product-agent-save": _ProductAgentSave,
        "product-preparation-status": _ProductPreparationStatus,
        "product-manifest-save": _ProductManifestSave,
        "product-snapshot-build": _ProductSnapshotBuild,
        "product-snapshot-read": _ProductSnapshotRead,
    }
    model = request_types[operation].model_validate(raw)
    if operation in (
        "runtime-start",
        "runtime-stop",
        "product-runtime-start",
        "product-runtime-stop",
    ):
        request = model
        assert isinstance(request, _RuntimeCommandRequest)
        expected_operation = (
            "START" if operation in ("runtime-start", "product-runtime-start") else "STOP"
        )
        if (
            request.command.operation != expected_operation
            or request.command.runtime_id != runtime_id
        ):
            raise _InputError("INVALID_REQUEST")
    return model


def _json(model: ContractModel) -> dict[str, Any]:
    return model.model_dump(mode="json", warnings=False)


def _identity(value: Any) -> dict[str, Any]:
    return {"boot_id": value.boot_id, "pid": value.pid, "start_time_ticks": value.start_time_ticks}


def _owner(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    return {
        "runtime_id": value.identity.runtime_id,
        "generation": value.identity.generation,
        "process": _identity(value.process),
        "state": value.state,
        "created_at": value.created_at.isoformat().replace("+00:00", "Z"),
        "updated_at": value.updated_at.isoformat().replace("+00:00", "Z"),
        "finished_at": None
        if value.finished_at is None
        else value.finished_at.isoformat().replace("+00:00", "Z"),
    }


def _command(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    acknowledged = value.acknowledged_by
    return {
        "command": _json(value.command),
        "outcome": value.outcome,
        "acknowledged_by": (
            None
            if acknowledged is None
            else {"runtime_id": acknowledged.runtime_id, "generation": acknowledged.generation}
        ),
        "runtime_state": value.runtime_state,
        "acknowledged_at": (
            None
            if value.acknowledged_at is None
            else value.acknowledged_at.isoformat().replace("+00:00", "Z")
        ),
    }


def _inspection(value: Any) -> dict[str, Any]:
    head = value.head
    process = value.process
    return {
        "observed_at": value.observed_at.isoformat().replace("+00:00", "Z"),
        "observation_atomic": False,
        "runtime_id": None if head is None else head.runtime_id,
        "storage_revision": None if head is None else head.revision,
        "last_generation": None if head is None else head.last_generation,
        "recovery_only": None if head is None else head.recovery_only,
        "owner": None if head is None else _owner(head.owner),
        "start_command": None if head is None else _command(head.start_command),
        "stop_command": None if head is None else _command(head.stop_command),
        "process": (
            None
            if process is None
            else {
                "requested_identity": _identity(process.requested_identity),
                "status": process.status,
                "observed_identity": None
                if process.observed_identity is None
                else _identity(process.observed_identity),
                "observed_at": process.observed_at.isoformat().replace("+00:00", "Z"),
                "process_state": process.process_state,
            }
        ),
        "lock_status": value.lock_status,
    }


def _data_for(
    operation: str, service: LocalControlService, model: ContractModel | None
) -> tuple[str, Any, int]:
    if operation == "runtime-inspect":
        return "OK", _inspection(service.runtime_inspect()), 0
    assert model is not None
    if isinstance(model, _ProjectSave):
        saved = service.save_project_revision(model.project, model.expected_previous_revision)
        return "OK", {"result": saved.value}, 0
    if isinstance(model, _ProjectRead):
        read_result = service.get_project_revision(model.project_id, model.revision)
        if read_result is None:
            return "NOT_FOUND", None, 3
        return "OK", _json(read_result), 0
    elif isinstance(model, _ProjectLatest):
        read_result = service.get_latest_project(model.project_id)
        if read_result is None:
            return "NOT_FOUND", None, 3
        return "OK", _json(read_result), 0
    elif isinstance(model, _SnapshotSave):
        saved = service.save_snapshot(model.snapshot)
        return "OK", {"result": saved.value}, 0
    elif isinstance(model, _SnapshotRead):
        snapshot_result = service.get_snapshot(model.project_id, model.snapshot_id)
        if snapshot_result is None:
            return "NOT_FOUND", None, 3
        return "OK", _json(snapshot_result), 0
    elif isinstance(model, _RuntimeCommandRequest):
        if operation == "runtime-start":
            command_result = service.runtime_start(model.command)
        else:
            command_result = service.runtime_stop(model.command)
        outcome = command_result.command.outcome
        status, code = {
            "SUCCEEDED": ("OK", 0),
            "PENDING": ("UNRESOLVED", 6),
            "UNKNOWN": ("UNRESOLVED", 6),
            "REJECTED": ("COMMAND_FAILED", 7),
            "FAILED": ("COMMAND_FAILED", 7),
        }[outcome]
        return (
            status,
            {
                "command": _command(command_result.command),
                "registration_receipt": (
                    None
                    if command_result.registration_receipt is None
                    else _json(command_result.registration_receipt)
                ),
                "inspection": _inspection(command_result.inspection),
                "wait_status": command_result.wait_status,
                "spawned_candidate": command_result.spawned_candidate,
            },
            code,
        )
    else:
        raise AssertionError("unhandled operation")
    raise AssertionError("unhandled operation")


def _product_data_for(
    operation: str, controller: ProductRuntimeProcessController, model: ContractModel | None
) -> tuple[str, Any, int]:
    if operation == "product-runtime-inspect":
        observed = controller.inspect()
        return (
            "OK",
            {**_inspection(observed), "child_log_path": observed.child_log_path},
            0,
        )
    assert isinstance(model, _RuntimeCommandRequest)
    if operation == "product-runtime-start":
        result = controller.start(model.command)
    else:
        result = controller.stop(model.command)
    record = result.command
    outcome = "UNKNOWN" if record is None else record.outcome
    status, code = {
        "SUCCEEDED": ("OK", 0),
        "PENDING": ("UNRESOLVED", 6),
        "UNKNOWN": ("UNRESOLVED", 6),
        "REJECTED": ("COMMAND_FAILED", 7),
        "FAILED": ("COMMAND_FAILED", 7),
    }[outcome]
    return (
        status,
        {
            "command": None if record is None else _command(record),
            "registration_receipt": (
                None if result.registration_receipt is None else _json(result.registration_receipt)
            ),
            "inspection": _inspection(result.inspection),
            "wait_status": result.wait_status,
            "spawned_candidate": result.spawned_candidate,
            "child_exit_code": result.child_exit_code,
            "child_log_path": result.child_log_path,
            "child_start_exit_code": result.child_start_exit_code,
            "child_diagnostic_tail": result.child_diagnostic_tail,
        },
        code,
    )


def _product_catalog_data_for(
    operation: str, service: ProductRepositoryService, model: ContractModel
) -> tuple[str, Any, int]:
    if isinstance(model, _ProductRepositorySave):
        result, directories = service.save_repository(
            model.repository, model.expected_settings_revision
        )
        return "OK", {"result": result.value, "project_directories": directories}, 0
    if isinstance(model, _ProductRepositoryRead):
        repository = service.get_repository(model.project_id)
        if repository is None:
            return "NOT_FOUND", None, 3
        return "OK", _json(repository), 0
    if isinstance(model, _ProductProfileStage):
        result = service.save_staged_profile(model.profile, model.expected_settings_revision)
        return "OK", {"result": result.value}, 0
    if isinstance(model, _ProductProfileEnable):
        return "OK", service.enable_profile(model.profile_id), 0
    if isinstance(model, _ProductProviderSettingsSave):
        try:
            return "OK", service.save_provider_settings(model.settings), 0
        except ProductProviderSettingsMissing:
            return "NOT_FOUND", None, 3
    if isinstance(model, _ProductProviderPolicyAdd):
        try:
            return (
                "OK",
                service.add_developer_policy(model.policy, model.expected_settings_sha256),
                0,
            )
        except ProductProviderSettingsMissing:
            return "NOT_FOUND", None, 3
    if isinstance(model, _ProductAgentSave):
        agent_result, stored_agent = service.save_agent(
            model.agent, model.expected_previous_revision
        )
        return "OK", {"result": agent_result.value, "agent": _json(stored_agent)}, 0
    if isinstance(model, _ProductProfileRead):
        profile = service.get_staged_profile(model.profile_id)
        if profile is None:
            return "NOT_FOUND", None, 3
        return "OK", _json(profile), 0
    if isinstance(model, _ProductPreparationStatus):
        return "OK", service.preparation_status(model.project_id, model.profile_ids), 0
    if isinstance(model, _ProductManifestSave):
        return "OK", {"result": service.save_manifest(model.manifest)}, 0
    if isinstance(model, _ProductSnapshotBuild):
        try:
            snapshot_build = service.build_snapshot(
                project_id=model.project_id,
                agent_ids=model.agent_ids,
                global_instructions=model.global_instructions,
                snapshot_id=model.snapshot_id,
                created_at=model.created_at,
                expected_developer_tool_policy_sha256=(model.expected_developer_tool_policy_sha256),
            )
        except ProductSnapshotMissingProject:
            return "NOT_FOUND", None, 3
        return (
            "OK",
            {
                "snapshot": _json(snapshot_build.snapshot),
                "provenance": _json(snapshot_build.provenance),
                "saved": {
                    "provenance": snapshot_build.provenance_saved.value,
                    "project": snapshot_build.project_saved.value,
                    "snapshot": snapshot_build.snapshot_saved.value,
                },
            },
            0,
        )
    assert isinstance(model, _ProductSnapshotRead)
    verified = service.get_verified_snapshot(model.project_id, model.snapshot_id)
    if verified is None:
        return "NOT_FOUND", None, 3
    snapshot, provenance = verified
    return "OK", {"snapshot": _json(snapshot), "provenance": _json(provenance)}, 0


_MESSAGES = {
    "INVALID_REQUEST": "The request is invalid.",
    "INPUT_IO": "The input could not be read safely.",
    "UNSAFE_STATE": "The state root or store is unsafe.",
    "CONFIGURATION_CONFLICT": "The configuration conflicts with stored state.",
    "PROJECT_REVISION_MISSING": "The referenced project revision is missing.",
    "STORAGE_UNAVAILABLE": "The configuration store is unavailable.",
    "STORAGE_CORRUPTION": "The configuration store is corrupt.",
    "UNSUPPORTED_STORAGE": "The configuration store format is unsupported.",
    "CONTROL_STORAGE": "The Runtime control store is unavailable.",
    "SPAWN_FAILED": "The Runtime owner could not be spawned.",
    "PRODUCT_RUNTIME_CONTROL": "The Product Runtime command could not be completed safely.",
    "PRODUCT_PROVISION_REFUSED": "Product infrastructure provisioning was refused or failed.",
    "PRODUCT_REPOSITORY_REFUSED": "Product repository settings were refused.",
    "PRODUCT_ATTEMPT_REFUSED": "The Product Attempt reconciliation was refused.",
    "PRODUCT_PROFILE_REFUSED": "The Product profile action was refused.",
    "OUTPUT_LIMIT": "The response exceeds the output limit.",
    "INTERNAL_ERROR": "The operation failed unexpectedly.",
}


def _error_code(error: Exception) -> str:
    if isinstance(error, (LocalControlServicePathError, EmptyOwnerPathError)):
        return "UNSAFE_STATE"
    if isinstance(error, ProductRuntimeProcessControllerInvalidInput):
        return "INVALID_REQUEST"
    if isinstance(error, ProductRuntimeProcessControllerError):
        return "PRODUCT_RUNTIME_CONTROL"
    from agent_harness.runtime.product_provisioning import ProductRuntimeProvisionError

    if isinstance(error, ProductRuntimeProvisionError):
        return "PRODUCT_PROVISION_REFUSED"
    if isinstance(error, ProductAttemptReconciliationError):
        return "PRODUCT_ATTEMPT_REFUSED"
    if isinstance(error, CodexProfileOperationRefused):
        return "PRODUCT_PROFILE_REFUSED"
    if isinstance(error, ProductRepositoryServicePathError):
        return "UNSAFE_STATE"
    if isinstance(error, ProductRepositoryServiceInvalidInput):
        return "INVALID_REQUEST"
    if isinstance(error, ProductRepositoryServiceError):
        return "PRODUCT_REPOSITORY_REFUSED"
    if isinstance(
        error,
        (
            _ArgumentFailure,
            _InputError,
            ValidationError,
            LocalControlServiceInvalidInput,
            EmptyOwnerInvalidInput,
        ),
    ):
        return error.code if isinstance(error, _InputError) else "INVALID_REQUEST"
    if isinstance(
        error,
        (
            ProjectRevisionConflict,
            SnapshotConflict,
            ProductCatalogConflict,
            CatalogEnablementRefused,
            CatalogReferenceError,
            ProductSnapshotError,
        ),
    ):
        return "CONFIGURATION_CONFLICT"
    if isinstance(error, ProjectRevisionMissing):
        return "PROJECT_REVISION_MISSING"
    if isinstance(error, StorageUnavailable):
        return "STORAGE_UNAVAILABLE"
    if isinstance(error, StorageCorruptionError):
        return "STORAGE_CORRUPTION"
    if isinstance(error, UnsupportedStorageFormat):
        return "UNSUPPORTED_STORAGE"
    if isinstance(error, EmptyOwnerStorageError):
        return "CONTROL_STORAGE"
    if isinstance(error, EmptyOwnerSpawnError):
        return "SPAWN_FAILED"
    return "INTERNAL_ERROR"


def _refusal_detail(error: Exception) -> dict[str, str] | None:
    """Return refusal codes or the offending provider setting name."""
    if isinstance(error, CodexProfileOperationRefused):
        return {"refusal": error.code}
    if isinstance(error, ProductProviderSettingsRefused):
        return {"field": error.field}
    if isinstance(error, ProfileNotEnabled):
        return {"refusal": "PROFILE_NOT_ENABLED"}
    if isinstance(error, RoleNotApproved):
        return {"refusal": "ROLE_NOT_APPROVED"}
    if isinstance(error, DefinitionTestOnlyRefused):
        return {"refusal": "DEFINITION_TEST_ONLY"}
    if isinstance(error, CatalogEnablementRefused):
        return {"refusal": "ENABLEMENT_REFUSED"}
    return None


def _envelope(operation: str | None, status: str, data: Any, error: str | None) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "operation": operation,
        "status": status,
        "data": data,
        "error": None if error is None else {"code": error, "message": _MESSAGES[error]},
    }


def _write(envelope: dict[str, Any]) -> int:
    try:
        payload = json.dumps(
            envelope, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode("ascii")
        if len(payload) > _MAX_OUTPUT and envelope["error"] is None:
            payload = json.dumps(
                _envelope(envelope["operation"], "ERROR", None, "OUTPUT_LIMIT"),
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode("ascii")
            exit_code = 5
        elif len(payload) > _MAX_OUTPUT:
            exit_code = 5
        else:
            exit_code = 0
    except Exception:
        payload = json.dumps(
            _envelope(envelope["operation"], "ERROR", None, "INTERNAL_ERROR"),
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("ascii")
        exit_code = 5
    try:
        sys.stdout.buffer.write(payload + b"\n")
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError):
        try:
            null_fd = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
            try:
                os.dup2(null_fd, sys.stdout.fileno())
            finally:
                os.close(null_fd)
        except (AttributeError, OSError, ValueError):
            pass
        return 5
    return exit_code


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments[:1] == ["codex-profile"]:
        from agent_harness.control_plane.codex_profile_commands import run

        return run(arguments[1:])
    parser = _parser()
    operation: str | None = None
    try:
        args = parser.parse_args(argv)
        operation = args.operation
        if args.live_codex and operation != "product-runtime-start":
            raise _InputError("INVALID_REQUEST")
        _ID.validate_python(args.runtime_id, strict=True)
        input_paths = args.input or []
        inspect_operation = operation in ("runtime-inspect", "product-runtime-inspect")
        no_input_operation = inspect_operation or operation in (
            "product-runtime-provision",
            "product-provider-settings-read",
            "product-manifest-read",
        )
        if (no_input_operation and input_paths) or (
            not no_input_operation and len(input_paths) != 1
        ):
            raise _InputError("INVALID_REQUEST")
        request: ContractModel | None = None
        if input_paths:
            raw = _read_input(input_paths[0])
            request = _validated_request(operation, raw, args.runtime_id)
        if operation == "product-runtime-provision":
            from agent_harness.runtime.product_provisioning import (
                provision_product_runtime_infrastructure,
            )

            result = provision_product_runtime_infrastructure(
                Path(args.state_root), args.runtime_id
            )
            status, data, exit_code = (
                "OK",
                {
                    "state_root": str(result.state_root),
                    "runtime_id": result.runtime_id,
                    "ready_for_start": result.ready_for_start,
                },
                0,
            )
        elif operation in ("product-repository-save", "product-repository-read"):
            assert request is not None
            product_service = ProductRepositoryService(Path(args.state_root), args.runtime_id)
            status, data, exit_code = _product_catalog_data_for(operation, product_service, request)
        elif operation in (
            "product-profile-stage",
            "product-profile-read",
            "product-profile-enable",
            "product-provider-settings-save",
            "product-provider-policy-add",
            "product-agent-save",
            "product-preparation-status",
            "product-manifest-save",
            "product-snapshot-build",
            "product-snapshot-read",
        ):
            assert request is not None
            product_service = ProductRepositoryService(Path(args.state_root), args.runtime_id)
            status, data, exit_code = _product_catalog_data_for(operation, product_service, request)
        elif operation == "product-provider-settings-read":
            product_service = ProductRepositoryService(Path(args.state_root), args.runtime_id)
            settings = product_service.read_provider_settings()
            if settings is None:
                status, data, exit_code = "NOT_FOUND", None, 3
            else:
                status, data, exit_code = "OK", settings, 0
        elif operation == "product-manifest-read":
            product_service = ProductRepositoryService(Path(args.state_root), args.runtime_id)
            manifest = product_service.get_manifest()
            if manifest is None:
                status, data, exit_code = "NOT_FOUND", None, 3
            else:
                status, data, exit_code = "OK", manifest.model_dump(mode="json"), 0
        elif operation.startswith("product-runtime-"):
            composition = None
            if args.live_codex:
                from agent_harness.runtime.product_live_composition import (
                    ProductLiveCodexComposition,
                )

                composition = ProductLiveCodexComposition()
            controller = ProductRuntimeProcessController(
                Path(args.state_root), args.runtime_id, _offline_composition=composition
            )
            status, data, exit_code = _product_data_for(operation, controller, request)
        elif operation == "product-attempt-reconcile":
            assert isinstance(request, _ProductAttemptReconcileRequest)
            projection = reconcile_product_attempt(
                Path(args.state_root),
                args.runtime_id,
                request.project_id,
                request.task_id,
                request.run_id,
                request.attempt_id,
                request.reason,
            )
            status, data, exit_code = "OK", _json(projection), 0
        else:
            service = LocalControlService(Path(args.state_root), args.runtime_id)
            status, data, exit_code = _data_for(operation, service, request)
        envelope = _envelope(operation, status, data, None)
        encoded_size = len(
            json.dumps(envelope, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        )
        if encoded_size > _MAX_OUTPUT:
            return _write(_envelope(operation, "ERROR", None, "OUTPUT_LIMIT")) or 5
        return _write(envelope) or exit_code
    except Exception as error:
        code = _error_code(error)
        if code == "INVALID_REQUEST":
            exit_code = 2
        elif code in ("CONFIGURATION_CONFLICT", "PROJECT_REVISION_MISSING"):
            exit_code = 4
        elif code == "PRODUCT_ATTEMPT_REFUSED":
            exit_code = 7
        elif code == "PRODUCT_PROFILE_REFUSED":
            exit_code = 4
        else:
            exit_code = 5
        return _write(_envelope(operation, "ERROR", _refusal_detail(error), code)) or exit_code


if __name__ == "__main__":
    raise SystemExit(main())
