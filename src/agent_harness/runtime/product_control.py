"""Existing-only Product Runtime command registration."""

from __future__ import annotations

import uuid
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import RuntimeCommand, RuntimeCommandRecord
from agent_harness.runtime.product_launch_binding import (
    ProductRuntimeLaunchBinding,
    product_runtime_resource_digest,
)
from agent_harness.runtime.product_resources import (
    ProductManifestObservation,
    ProductProviderRuntimeConfigurationLoader,
    ProductResourcePathError,
    ProductResourceStoreError,
    ProductRuntimeManifestLoader,
    _check_resource_directories,
    _developer_tool_bindings_identity,
    _preflight_file,
    _preflight_owner_lock,
    _preflight_sqlite,
    _resource_directory_paths,
    _safe_root,
    _StoreFormat,
    derive_product_runtime_paths,
)
from agent_harness.state.runtime_control import (
    RegisterCommand,
    RuntimeControlHead,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_MAX_CAS_ATTEMPTS = 3
_CONTROL_BUSY_TIMEOUT = 0.05
_COMMAND_ID = TypeAdapter(OpaqueId)
_CONTROL_FORMAT = _StoreFormat(
    "runtime-control.sqlite", 1096111179, 1, "agent-harness-runtime-control"
)


class ProductRuntimeCommandError(Exception):
    """The existing Product Runtime command journal is unavailable or unsafe."""


class ProductRuntimeCommandService:
    """Register immutable START/STOP requests without owning a Runtime process."""

    def __init__(self, state_root: Path, runtime_id: str) -> None:
        self._state_root = state_root
        self._runtime_id = runtime_id
        try:
            self._manifest_loader = ProductRuntimeManifestLoader(state_root)
            self._manifest: ProductManifestObservation = self._manifest_loader.load(runtime_id)
            self._provider_runtime_loader = ProductProviderRuntimeConfigurationLoader(state_root)
            self._root_identity = _safe_root(state_root)
            paths = derive_product_runtime_paths(state_root)
            self._developer_binding_root_identity = _developer_tool_bindings_identity(
                paths.developer_tool_bindings
            )
            self._control_path = state_root / "runtime-control.sqlite"
            self._control_identity = _preflight_file(self._control_path)
            _preflight_sqlite(
                self._control_path, self._control_identity, _CONTROL_FORMAT, runtime_id
            )
            self._control = SQLiteRuntimeControlStore(
                self._control_path,
                runtime_id,
                mode="PRODUCT_DISPATCH",
                existing_only=True,
                timeout=_CONTROL_BUSY_TIMEOUT,
            )
            if _preflight_file(self._control_path) != self._control_identity:
                raise ProductResourceStoreError("Runtime control identity changed during open")
            if self._control.mode != "PRODUCT_DISPATCH":
                raise ProductResourceStoreError("Product dispatch control mode is required")
            if self._control.get_head().runtime_id != runtime_id:
                raise ProductResourceStoreError("Runtime control identity does not match")
        except Exception as error:
            raise ProductRuntimeCommandError(
                "existing Product Runtime command resources are invalid"
            ) from error

    def register(self, command: RuntimeCommand) -> RuntimeControlReceipt:
        """Durably register a validated command; this does not execute it."""
        if not isinstance(command, RuntimeCommand):
            raise ProductRuntimeCommandError("a validated Runtime command is required")
        if command.runtime_id != self._runtime_id:
            raise ProductRuntimeCommandError("command Runtime ID does not match")
        if command.operation == "START":
            if command.execution_basis not in (None, "FIXED_FAKE_V1"):
                raise ProductRuntimeCommandError(
                    "ordinary Product START cannot select a provider execution basis"
                )
            command = command.model_copy(update={"execution_basis": "FIXED_FAKE_V1"})

        return self._register_validated(command)

    def register_offline_test_start(
        self, command: RuntimeCommand, *, composition: object
    ) -> RuntimeControlReceipt:
        """Private fixture-only START registration guarded by the exact code-owned composition."""
        from agent_harness.runtime.product_offline_composition import (
            ProductOfflineComposition,
        )

        if type(composition) is not ProductOfflineComposition:
            raise ProductRuntimeCommandError("offline test composition is invalid")
        if (
            not isinstance(command, RuntimeCommand)
            or command.operation != "START"
            or command.runtime_id != self._runtime_id
            or command.execution_basis not in (None, "CODEX_PROCESS_BOUND_V1")
        ):
            raise ProductRuntimeCommandError("offline test START input is invalid")
        try:
            composition.validate_service(self, command)
        except Exception as error:
            raise ProductRuntimeCommandError("offline test composition pins are invalid") from error
        return self._register_validated(
            command.model_copy(update={"execution_basis": "CODEX_PROCESS_BOUND_V1"})
        )

    def register_systemd_test_start(
        self, command: RuntimeCommand, *, composition: object
    ) -> RuntimeControlReceipt:
        """Register the private real-systemd/fake-AppServer integration-test mode."""
        from agent_harness.runtime.product_systemd_fake_composition import (
            ProductSystemdFakeComposition,
        )

        if type(composition) is not ProductSystemdFakeComposition:
            raise ProductRuntimeCommandError("systemd test composition is invalid")
        if (
            not isinstance(command, RuntimeCommand)
            or command.operation != "START"
            or command.runtime_id != self._runtime_id
            or command.execution_basis not in (None, "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
        ):
            raise ProductRuntimeCommandError("systemd test START input is invalid")
        try:
            composition.validate_service(self, command)
        except Exception as error:
            raise ProductRuntimeCommandError("systemd test composition pins are invalid") from error
        return self._register_validated(
            command.model_copy(update={"execution_basis": "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"})
        )

    def register_live_start(
        self, command: RuntimeCommand, *, composition: object
    ) -> RuntimeControlReceipt:
        """Register an explicitly owner-selected live START for the pinned Codex binary."""
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

        if type(composition) is not ProductLiveCodexComposition:
            raise ProductRuntimeCommandError("live composition is invalid")
        if (
            not isinstance(command, RuntimeCommand)
            or command.operation != "START"
            or command.runtime_id != self._runtime_id
            or command.execution_basis not in (None, "CODEX_PROCESS_BOUND_V1")
        ):
            raise ProductRuntimeCommandError("live START input is invalid")
        try:
            composition.validate_service(self, command)
        except Exception as error:
            raise ProductRuntimeCommandError("live composition pins are invalid") from error
        return self._register_validated(
            command.model_copy(update={"execution_basis": "CODEX_PROCESS_BOUND_V1"})
        )

    def _register_validated(self, command: RuntimeCommand) -> RuntimeControlReceipt:
        """Persist a command whose execution basis was selected by an allowed private path."""

        for _attempt in range(_MAX_CAS_ATTEMPTS):
            self._revalidate()
            head = self._control.get_head()
            request = RuntimeControlWriteRequest(
                write_id=f"write.product-command.{uuid.uuid4().hex}",
                runtime_id=self._runtime_id,
                expected_revision=head.revision,
                operation=RegisterCommand(command=command),
            )
            try:
                receipt = self._control.apply(request)
            except RuntimeControlStoreConflict as error:
                if str(error) == "expected Runtime control revision is stale":
                    continue
                raise
            except Exception as error:
                try:
                    self._revalidate()
                    observed_receipt = self._control.get_receipt(request.write_id)
                    current = self._control.get_command(command.command_id)
                except Exception as read_error:
                    raise ProductRuntimeCommandError(
                        "Runtime command registration outcome is uncertain"
                    ) from read_error
                if (
                    observed_receipt is None
                    or observed_receipt.operation != "REGISTER_COMMAND"
                    or observed_receipt.runtime_id != self._runtime_id
                    or not observed_receipt.command_refs
                    or not any(
                        ref.entity_id == command.command_id for ref in observed_receipt.command_refs
                    )
                    or current is None
                    or current.command != command
                ):
                    raise ProductRuntimeCommandError(
                        "Runtime command registration outcome is uncertain"
                    ) from error
                return observed_receipt
            return receipt
        raise ProductRuntimeCommandError("Runtime control head kept changing")

    def get_head(self) -> RuntimeControlHead:
        """Read the current head after revalidating the existing-only pins."""
        try:
            self._revalidate()
            return self._control.get_head()
        except Exception as error:
            raise ProductRuntimeCommandError(
                "Product Runtime control head is unavailable"
            ) from error

    def get_command(self, command_id: str) -> RuntimeCommandRecord | None:
        """Read one exact command after revalidating the existing-only pins."""
        try:
            valid_id = _COMMAND_ID.validate_python(command_id)
            self._revalidate()
            return self._control.get_command(valid_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ProductRuntimeCommandError("Runtime command ID is invalid") from error
        except Exception as error:
            raise ProductRuntimeCommandError("Product Runtime command is unavailable") from error

    def pin_launch_binding(
        self, *, start_command_id: str | None = None
    ) -> ProductRuntimeLaunchBinding:
        """Return revalidated resource pins and, for START, its exact persisted basis."""
        try:
            self._revalidate()
            provider_runtime = self._provider_runtime_loader.load()
            execution_basis = None
            if start_command_id is not None:
                valid_command_id = _COMMAND_ID.validate_python(start_command_id)
                command_record = self._control.get_command(valid_command_id)
                if (
                    command_record is None
                    or command_record.outcome != "PENDING"
                    or command_record.command.operation != "START"
                    or command_record.command.runtime_id != self._runtime_id
                    or command_record.command.execution_basis is None
                ):
                    raise ProductRuntimeCommandError("pending START execution basis is unavailable")
                execution_basis = command_record.command.execution_basis
            root_device, root_inode = self._root_identity
            control_device, control_inode = self._control_identity
            paths = derive_product_runtime_paths(self._state_root)
            project_ids = tuple(project.project_id for project in self._manifest.manifest.projects)
            database_paths = {
                "runtime-control.sqlite": paths.runtime_control,
                "configuration.sqlite": paths.configuration,
                "product-catalog.sqlite": paths.product_catalog,
                "tasks.sqlite": paths.tasks,
                "execution.sqlite": paths.execution,
                "invocations.sqlite": paths.invocations,
                "artifacts.sqlite": paths.artifacts,
                "product-submissions.sqlite": paths.product_submissions,
                "product-task-resumes.sqlite": paths.product_task_resumes,
                "product-task-cancellations.sqlite": paths.product_task_cancellations,
            }
            database_identities = {
                name: _preflight_file(path) for name, path in database_paths.items()
            }
            directory_identities = _check_resource_directories(
                paths, project_ids, allow_missing=False
            )
            if set(_resource_directory_paths(paths, project_ids)) != set(directory_identities):
                raise ProductResourcePathError("fixed Product Runtime directory set changed")
            owner_lock_identity = _preflight_owner_lock(self._state_root / "runtime-owner.lock")
            if (
                _developer_tool_bindings_identity(paths.developer_tool_bindings)
                != self._developer_binding_root_identity
            ):
                raise ProductResourcePathError("Developer binding directory identity changed")
            resource_digest = product_runtime_resource_digest(
                runtime_id=self._runtime_id,
                project_ids=project_ids,
                root_identity=self._root_identity,
                manifest_identity=(
                    self._manifest.device,
                    self._manifest.inode,
                    self._manifest.digest,
                ),
                database_identities=database_identities,
                owner_lock_identity=owner_lock_identity,
                directory_identities=directory_identities,
                developer_binding_root_identity=self._developer_binding_root_identity,
            )
            return ProductRuntimeLaunchBinding(
                root_device=root_device,
                root_inode=root_inode,
                manifest_device=self._manifest.device,
                manifest_inode=self._manifest.inode,
                manifest_sha256=self._manifest.digest,
                control_device=control_device,
                control_inode=control_inode,
                resource_digest=resource_digest,
                provider_runtime_digest=provider_runtime.launch_digest,
                execution_basis=execution_basis,
            )
        except Exception as error:
            raise ProductRuntimeCommandError(
                "Product Runtime launch binding is unavailable"
            ) from error

    def _revalidate(self) -> None:
        try:
            if _safe_root(self._state_root) != self._root_identity:
                raise ProductResourcePathError("state root identity changed")
            paths = derive_product_runtime_paths(self._state_root)
            if (
                _developer_tool_bindings_identity(paths.developer_tool_bindings)
                != self._developer_binding_root_identity
            ):
                raise ProductResourcePathError("Developer binding directory identity changed")
            self._manifest_loader.revalidate(self._manifest)
            if _preflight_file(self._control_path) != self._control_identity:
                raise ProductResourceStoreError("Runtime control identity changed")
            _preflight_sqlite(
                self._control_path,
                self._control_identity,
                _CONTROL_FORMAT,
                self._runtime_id,
            )
            if (
                self._control.mode != "PRODUCT_DISPATCH"
                or self._control.get_head().runtime_id != self._runtime_id
            ):
                raise ProductResourceStoreError("Runtime control identity does not match")
        except Exception as error:
            raise ProductRuntimeCommandError(
                "Product Runtime command resources changed or became invalid"
            ) from error
