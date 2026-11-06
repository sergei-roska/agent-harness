"""Existing-only Product Runtime command registration."""

from __future__ import annotations

import uuid
from pathlib import Path

from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.product_resources import (
    ProductManifestObservation,
    ProductResourcePathError,
    ProductResourceStoreError,
    ProductRuntimeManifestLoader,
    _preflight_file,
    _preflight_sqlite,
    _safe_root,
    _StoreFormat,
)
from agent_harness.state.runtime_control import (
    RegisterCommand,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

_MAX_CAS_ATTEMPTS = 3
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
            self._root_identity = _safe_root(state_root)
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
            return receipt
        raise ProductRuntimeCommandError("Runtime control head kept changing")

    def _revalidate(self) -> None:
        try:
            if _safe_root(self._state_root) != self._root_identity:
                raise ProductResourcePathError("state root identity changed")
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
