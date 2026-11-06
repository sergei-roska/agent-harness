"""Fake-only Product Runtime child START bootstrap."""

from __future__ import annotations

import uuid
from pathlib import Path

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.runtime.local import (
    LocalOwnerLock,
    read_current_process_identity,
)
from agent_harness.runtime.product_generation import ProductRuntimeGeneration
from agent_harness.runtime.product_resources import (
    ProductRuntimeResourceFactory,
    ProductRuntimeResources,
)
from agent_harness.state.runtime_control import (
    ClaimStart,
    Ready,
    RequireRecovery,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)

_MAX_CAS_ATTEMPTS = 3


class ProductRuntimeStartupError(Exception):
    """The requested Product Runtime START cannot be safely acknowledged."""


def start_product_runtime(
    state_root: Path, runtime_id: str, start_command_id: str
) -> ProductRuntimeGeneration:
    """Claim one pending START, acknowledge READY, and retain its owner lock."""
    owner_lock = LocalOwnerLock(state_root, existing_only=True)
    returned = False
    resources: ProductRuntimeResources | None = None
    owner_identity: RuntimeOwnerIdentity | None = None
    try:
        owner_lock.acquire()
        resources = ProductRuntimeResourceFactory(state_root, runtime_id).open_existing()
        _validate_pending_start(resources, runtime_id, start_command_id)
        head = resources.control.get_head()
        owner_identity = RuntimeOwnerIdentity(
            runtime_id=runtime_id,
            generation=head.last_generation + 1,
            owner_token=uuid.uuid4().hex + uuid.uuid4().hex,
        )
        process_identity = read_current_process_identity()
        _apply_claim(resources, owner_lock, owner_identity, process_identity, start_command_id)
        _apply_ready(resources, owner_lock, owner_identity, process_identity, start_command_id)
        generation = ProductRuntimeGeneration(resources, owner_lock, owner_identity)
        returned = True
        return generation
    except Exception as error:
        if resources is not None and owner_identity is not None:
            _record_recovery(resources, owner_lock, owner_identity)
        raise ProductRuntimeStartupError("Product Runtime START bootstrap failed") from error
    finally:
        if not returned:
            owner_lock.close()


def _validate_pending_start(
    resources: ProductRuntimeResources, runtime_id: str, command_id: str
) -> RuntimeCommand:
    if resources.manifest_observation.manifest.runtime_id != runtime_id:
        raise ProductRuntimeStartupError("manifest Runtime identity does not match")
    if resources.control.mode != "PRODUCT_DISPATCH":
        raise ProductRuntimeStartupError("Product dispatch control mode is required")
    head = resources.control.get_head()
    if head.runtime_id != runtime_id or head.recovery_only:
        raise ProductRuntimeStartupError("Runtime control journal is fenced or mismatched")
    command = resources.control.get_command(command_id)
    if (
        command is None
        or command.outcome != "PENDING"
        or command.command.operation != "START"
        or command.command.runtime_id != runtime_id
        or command.command.target_generation != head.last_generation
    ):
        raise ProductRuntimeStartupError("START command is not pending for the next generation")
    if head.owner is not None and head.owner.state not in ("STOPPED", "FAILED"):
        raise ProductRuntimeStartupError("previous owner generation is not terminal")
    if head.start_command is not None or head.stop_command is not None:
        raise ProductRuntimeStartupError("Runtime already has a bound command")
    return command.command


def _apply_claim(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    owner_identity: RuntimeOwnerIdentity,
    process_identity: LocalProcessIdentity,
    command_id: str,
) -> None:
    for _attempt in range(_MAX_CAS_ATTEMPTS):
        _validate_owner_prerequisites(resources, owner_lock, owner_identity, process_identity)
        head = resources.control.get_head()
        try:
            resources.control.apply(
                RuntimeControlWriteRequest(
                    write_id=_write_id("product-start-claim"),
                    runtime_id=owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=ClaimStart(
                        command_id=command_id,
                        owner_identity=owner_identity,
                        process_identity=process_identity,
                    ),
                )
            )
            return
        except RuntimeControlStoreConflict as error:
            if str(error) != "expected Runtime control revision is stale":
                raise
    raise ProductRuntimeStartupError("Runtime control head kept changing during START claim")


def _apply_ready(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    owner_identity: RuntimeOwnerIdentity,
    process_identity: LocalProcessIdentity,
    command_id: str,
) -> None:
    for _attempt in range(_MAX_CAS_ATTEMPTS):
        _validate_owner_prerequisites(resources, owner_lock, owner_identity, process_identity)
        head = resources.control.get_head()
        if (
            head.owner is None
            or head.owner.identity != owner_identity
            or head.owner.state != "STARTING"
        ):
            raise ProductRuntimeStartupError("claimed owner is not STARTING")
        try:
            resources.control.apply(
                RuntimeControlWriteRequest(
                    write_id=_write_id("product-start-ready"),
                    runtime_id=owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=Ready(command_id=command_id, owner_identity=owner_identity),
                )
            )
            return
        except RuntimeControlStoreConflict as error:
            if str(error) != "expected Runtime control revision is stale":
                raise
    raise ProductRuntimeStartupError("Runtime control head kept changing during READY")


def _validate_owner_prerequisites(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    owner_identity: RuntimeOwnerIdentity,
    process_identity: LocalProcessIdentity,
) -> None:
    owner_lock.validate_for_root(
        resources.paths.state_root,
        (resources.root_device, resources.root_inode),
    )
    resources.validate()
    if read_current_process_identity() != process_identity:
        raise ProductRuntimeStartupError("current process identity changed during START")


def _record_recovery(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    owner_identity: RuntimeOwnerIdentity,
) -> None:
    try:
        for _attempt in range(_MAX_CAS_ATTEMPTS):
            owner_lock.validate_for_root(
                resources.paths.state_root,
                (resources.root_device, resources.root_inode),
            )
            resources.validate_storage()
            head = resources.control.get_head()
            if head.owner is None or head.owner.identity != owner_identity:
                return
            if head.owner.state == "RECOVERY_REQUIRED":
                return
            if head.owner.state not in ("STARTING", "RUNNING"):
                return
            try:
                resources.control.apply(
                    RuntimeControlWriteRequest(
                        write_id=_write_id("product-start-recovery"),
                        runtime_id=owner_identity.runtime_id,
                        expected_revision=head.revision,
                        operation=RequireRecovery(
                            owner_identity=owner_identity,
                            reason="Product Runtime START bootstrap did not complete",
                        ),
                    )
                )
                return
            except RuntimeControlStoreConflict as error:
                if str(error) != "expected Runtime control revision is stale":
                    return
    except Exception:
        return


def _write_id(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRuntimeStartupError", "start_product_runtime"]
