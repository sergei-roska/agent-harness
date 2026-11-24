"""Fake-only Product Runtime child START bootstrap."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.core.product_runner_types import ProcessBoundary
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, load_recovery_capsule
from agent_harness.runtime.local import (
    LocalOwnerLock,
    read_current_process_identity,
)
from agent_harness.runtime.product_generation import ProductRuntimeGeneration
from agent_harness.runtime.product_launch_binding import ProductRuntimeLaunchBinding
from agent_harness.runtime.product_recovery import recover_abandoned_product_generation
from agent_harness.runtime.product_resources import (
    ProductRuntimeResourceFactory,
    ProductRuntimeResources,
    _preflight_owner_lock,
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


def _composition_basis(composition: object | None) -> str | None:
    if composition is None:
        return None
    from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
    from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
    from agent_harness.runtime.product_systemd_fake_composition import (
        ProductSystemdFakeComposition,
    )

    if type(composition) in (ProductOfflineComposition, ProductLiveCodexComposition):
        return "CODEX_PROCESS_BOUND_V1"
    if type(composition) is ProductSystemdFakeComposition:
        return "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
    return None


def start_product_runtime(
    state_root: Path,
    runtime_id: str,
    start_command_id: str,
    *,
    expected_launch_binding: ProductRuntimeLaunchBinding,
    process_boundary: ProcessBoundary | None = None,
    _manager_capture: Any = None,
    _offline_composition: Any = None,
) -> ProductRuntimeGeneration:
    """Claim one pending START, acknowledge READY, and retain its owner lock."""
    owner_lock = LocalOwnerLock(state_root, existing_only=True)
    returned = False
    resources: ProductRuntimeResources | None = None
    owner_identity: RuntimeOwnerIdentity | None = None
    try:
        owner_lock.acquire()
        resources = ProductRuntimeResourceFactory(
            state_root,
            runtime_id,
            expected_provider_runtime_digest=expected_launch_binding.provider_runtime_digest,
            execution_basis=expected_launch_binding.execution_basis,
        ).open_existing()
        _require_launch_binding(resources, owner_lock, expected_launch_binding)
        head = resources.control.get_head()
        owner = head.owner
        process_bound = expected_launch_binding.execution_basis in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        )
        if process_bound:
            from agent_harness.runtime.product_live_composition import (
                ProductLiveCodexComposition,
            )
            from agent_harness.runtime.product_offline_composition import (
                ProductOfflineComposition,
            )
            from agent_harness.runtime.product_systemd_fake_composition import (
                ProductSystemdFakeComposition,
            )

            expected_compositions = (
                (ProductSystemdFakeComposition,)
                if expected_launch_binding.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
                else (ProductOfflineComposition, ProductLiveCodexComposition)
            )
            if type(_offline_composition) not in expected_compositions:
                raise ProductRuntimeStartupError(
                    "process-bound START requires its exact private composition"
                )
            if process_boundary is not None:
                raise ProductRuntimeStartupError(
                    "legacy process boundary cannot be combined with Codex process-bound startup"
                )
            if _manager_capture is not None:
                raise ProductRuntimeStartupError(
                    "manager capture alone cannot select process-bound START"
                )
        if _offline_composition is not None:
            from agent_harness.runtime.product_live_composition import (
                ProductLiveCodexComposition,
            )
            from agent_harness.runtime.product_offline_composition import (
                ProductOfflineComposition,
            )
            from agent_harness.runtime.product_systemd_fake_composition import (
                ProductSystemdFakeComposition,
            )

            if type(_offline_composition) not in (
                ProductOfflineComposition,
                ProductSystemdFakeComposition,
                ProductLiveCodexComposition,
            ):
                raise ProductRuntimeStartupError("private offline composition is invalid")
            if _composition_basis(_offline_composition) != expected_launch_binding.execution_basis:
                raise ProductRuntimeStartupError("private composition basis differs from START")
            try:
                _offline_composition.validate(resources, expected_launch_binding)
            except Exception as error:
                raise ProductRuntimeStartupError(
                    "private offline composition pins do not match before recovery or claim"
                ) from error
        if (
            owner is not None
            and owner.execution_basis
            in ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
            and _offline_composition is None
        ):
            raise ProductRuntimeStartupError(
                "process-bound abandoned owner requires its private offline composition"
            )
        if (
            owner is not None
            and owner.execution_basis
            in (
                "CODEX_PROCESS_BOUND_V1",
                "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
            )
            and _composition_basis(_offline_composition) != owner.execution_basis
        ):
            raise ProductRuntimeStartupError("abandoned owner composition basis differs")
        if _offline_composition is not None:
            _validate_pending_start(
                resources,
                runtime_id,
                start_command_id,
                expected_launch_binding,
                allow_abandoned_owner=True,
            )
        if owner is not None and (
            owner.state in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED")
            or head.recovery_only
        ):
            assessment = recover_abandoned_product_generation(
                resources,
                owner_lock,
                expected_resource_digest=expected_launch_binding.resource_digest,
                process_boundary=process_boundary,
                offline_composition=_offline_composition,
            )
            if assessment.status == "GLOBAL_UNSAFE":
                raise ProductRuntimeStartupError(
                    "abandoned Product generation remains recovery-fenced"
                )
        _validate_pending_start(resources, runtime_id, start_command_id, expected_launch_binding)
        if process_bound:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                raise ProductRuntimeStartupError(
                    "synchronous process-bound START cannot run inside an active event loop"
                )
        head = resources.control.get_head()
        owner_identity = RuntimeOwnerIdentity(
            runtime_id=runtime_id,
            generation=head.last_generation + 1,
            owner_token=uuid.uuid4().hex + uuid.uuid4().hex,
        )
        capsule_digest = resources.capture_provider_recovery_capsule(owner_identity.generation)
        process_identity = read_current_process_identity()
        _require_launch_binding(resources, owner_lock, expected_launch_binding)
        _validate_pending_start(resources, runtime_id, start_command_id, expected_launch_binding)
        _apply_claim(
            resources,
            owner_lock,
            owner_identity,
            process_identity,
            start_command_id,
            expected_launch_binding,
            capsule_digest,
            _offline_composition=_offline_composition,
        )
        _apply_ready(
            resources,
            owner_lock,
            owner_identity,
            process_identity,
            start_command_id,
            expected_launch_binding,
            capsule_digest,
            _offline_composition=_offline_composition,
        )
        if process_bound:
            generation = asyncio.run(
                ProductRuntimeGeneration._prepare_process_bound_owner(
                    resources,
                    owner_lock,
                    owner_identity,
                    _offline_composition=_offline_composition,
                )
            )
        else:
            generation = ProductRuntimeGeneration(
                resources,
                owner_lock,
                owner_identity,
                process_boundary=process_boundary,
            )
        returned = True
        return generation
    except Exception as error:
        if resources is not None and owner_identity is not None:
            _record_recovery(resources, owner_lock, owner_identity, expected_launch_binding)
        raise ProductRuntimeStartupError("Product Runtime START bootstrap failed") from error
    finally:
        if not returned:
            owner_lock.close()


def _validate_pending_start(
    resources: ProductRuntimeResources,
    runtime_id: str,
    command_id: str,
    expected_launch_binding: ProductRuntimeLaunchBinding,
    *,
    allow_claimed: bool = False,
    allow_abandoned_owner: bool = False,
) -> RuntimeCommand:
    if resources.manifest_observation.manifest.runtime_id != runtime_id:
        raise ProductRuntimeStartupError("manifest Runtime identity does not match")
    if resources.control.mode != "PRODUCT_DISPATCH":
        raise ProductRuntimeStartupError("Product dispatch control mode is required")
    head = resources.control.get_head()
    if head.runtime_id != runtime_id:
        raise ProductRuntimeStartupError("Runtime control journal identity does not match")
    if (
        head.recovery_only
        and not allow_abandoned_owner
        and not (head.owner is not None and head.owner.state == "FAILED")
    ):
        raise ProductRuntimeStartupError("Runtime control journal is fenced or mismatched")
    command = resources.control.get_command(command_id)
    if (
        command is None
        or command.outcome not in (("PENDING", "SUCCEEDED") if allow_claimed else ("PENDING",))
        or command.command.operation != "START"
        or command.command.runtime_id != runtime_id
        or command.command.target_generation
        != (head.last_generation - 1 if allow_claimed else head.last_generation)
        or command.command.execution_basis is None
        or command.command.execution_basis != expected_launch_binding.execution_basis
    ):
        raise ProductRuntimeStartupError("START command is not pending for the next generation")
    if allow_claimed:
        if (
            head.owner is None
            or head.owner.state != "STARTING"
            or head.owner.identity.generation != head.last_generation
            or head.start_command is None
            or head.start_command.command.command_id != command_id
            or head.stop_command is not None
        ):
            raise ProductRuntimeStartupError("claimed START does not match its owner")
    elif not allow_abandoned_owner:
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
    expected_launch_binding: ProductRuntimeLaunchBinding,
    capsule_digest: str | None,
    *,
    _offline_composition: Any = None,
) -> None:
    for _attempt in range(_MAX_CAS_ATTEMPTS):
        _validate_owner_prerequisites(
            resources,
            owner_lock,
            owner_identity,
            process_identity,
            command_id,
            expected_launch_binding,
            capsule_digest,
            _offline_composition=_offline_composition,
        )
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
                        resource_digest=expected_launch_binding.resource_digest,
                        provider_recovery_capsule_digest=capsule_digest,
                        execution_basis=expected_launch_binding.execution_basis,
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
    expected_launch_binding: ProductRuntimeLaunchBinding,
    capsule_digest: str | None,
    *,
    _offline_composition: Any = None,
) -> None:
    for _attempt in range(_MAX_CAS_ATTEMPTS):
        _validate_owner_prerequisites(
            resources,
            owner_lock,
            owner_identity,
            process_identity,
            command_id,
            expected_launch_binding,
            capsule_digest,
            allow_claimed=True,
            _offline_composition=_offline_composition,
        )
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
    command_id: str,
    expected_launch_binding: ProductRuntimeLaunchBinding,
    capsule_digest: str | None,
    *,
    allow_claimed: bool = False,
    _offline_composition: Any = None,
) -> None:
    if _composition_basis(_offline_composition) != expected_launch_binding.execution_basis and (
        expected_launch_binding.execution_basis
        in ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
    ):
        raise ProductRuntimeStartupError("START composition differs from its persisted basis")
    _validate_pending_start(
        resources,
        owner_identity.runtime_id,
        command_id,
        expected_launch_binding,
        allow_claimed=allow_claimed,
    )
    owner_lock.validate_for_root(
        resources.paths.state_root,
        (resources.root_device, resources.root_inode),
    )
    resources.validate()
    resources.validate_provider_recovery_capsule(owner_identity.generation, capsule_digest)
    if expected_launch_binding.execution_basis in (
        "CODEX_PROCESS_BOUND_V1",
        "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
    ):
        if capsule_digest is None:
            raise ProductRuntimeStartupError("process-bound START requires a retained V2 capsule")
        recaptured_digest = resources.capture_provider_recovery_capsule(owner_identity.generation)
        if recaptured_digest != capsule_digest:
            raise ProductRuntimeStartupError(
                "process-bound START Project/profile bindings changed before claim"
            )
        capsule = load_recovery_capsule(
            resources.invocations,
            owner_identity.runtime_id,
            owner_identity.generation,
            expected_sha256=capsule_digest,
        )
        if _offline_composition is not None:
            _offline_composition.validate_capsule(capsule)
        project_ids = {binding.project_id for binding in resources.bindings}
        capsule_pairs = (
            tuple(sorted(capsule.project_profiles)) if type(capsule) is RecoveryCapsuleV2 else ()
        )
        if (
            type(capsule) is not RecoveryCapsuleV2
            or not capsule_pairs
            or (
                {project for project, _profile in capsule_pairs} != project_ids
                or {profile for _project, profile in capsule_pairs}
                != {item.profile_id for item in capsule.profiles}
            )
        ):
            raise ProductRuntimeStartupError(
                "process-bound START capsule membership is incomplete or invalid"
            )
    _require_launch_binding(resources, owner_lock, expected_launch_binding)
    if read_current_process_identity() != process_identity:
        raise ProductRuntimeStartupError("current process identity changed during START")


def _record_recovery(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    owner_identity: RuntimeOwnerIdentity,
    expected_launch_binding: ProductRuntimeLaunchBinding,
) -> None:
    try:
        for _attempt in range(_MAX_CAS_ATTEMPTS):
            owner_lock.validate_for_root(
                resources.paths.state_root,
                (resources.root_device, resources.root_inode),
            )
            resources.validate_storage()
            resources.revalidate_manifest()
            _require_launch_binding(resources, owner_lock, expected_launch_binding)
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


def _require_launch_binding(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    expected: ProductRuntimeLaunchBinding,
) -> None:
    if not isinstance(expected, ProductRuntimeLaunchBinding):
        raise ProductRuntimeStartupError("parent launch binding is invalid")
    if expected.execution_basis is None:
        raise ProductRuntimeStartupError("parent launch binding has no execution basis")
    resources.validate()
    owner_lock.validate_for_root(
        resources.paths.state_root,
        (resources.root_device, resources.root_inode),
    )
    owner_lock_identity = _preflight_owner_lock(resources.paths.state_root / "runtime-owner.lock")
    control_identity = next(
        (
            (device, inode)
            for name, device, inode in resources.database_identities
            if name == "runtime-control.sqlite"
        ),
        None,
    )
    if control_identity is None:
        raise ProductRuntimeStartupError("opened Runtime control identity is unavailable")
    actual = ProductRuntimeLaunchBinding(
        root_device=resources.root_device,
        root_inode=resources.root_inode,
        manifest_device=resources.manifest_observation.device,
        manifest_inode=resources.manifest_observation.inode,
        manifest_sha256=resources.manifest_observation.digest,
        control_device=control_identity[0],
        control_inode=control_identity[1],
        resource_digest=resources.fixed_resource_digest(owner_lock_identity),
        provider_runtime_digest=resources.provider_runtime_observation.launch_digest,
        execution_basis=expected.execution_basis,
    )
    if actual != expected:
        raise ProductRuntimeStartupError("parent launch binding does not match opened resources")


def _write_id(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRuntimeStartupError", "start_product_runtime"]
