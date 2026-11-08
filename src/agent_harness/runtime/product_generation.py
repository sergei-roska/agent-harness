"""Generation-scoped offline Product Runtime dispatch and STOP fence."""

from __future__ import annotations

import asyncio
import stat
import threading
import uuid
from dataclasses import dataclass
from typing import Literal

from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    ProcessBoundary,
    ProcessBoundaryContext,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    ProcessBoundaryV2,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    load_recovery_capsule,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.runner import (
    CodexRunnerComposition,
    CodexRunnerSettings,
    compose_codex_runner,
)
from agent_harness.runtime.local import LocalOwnerLock, read_current_process_identity
from agent_harness.runtime.product_owner_operation import (
    LaunchHandler,
    ProductOwnerOperationCoordinator,
    ProductOwnerOperationPinSet,
    ResolutionHandler,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_resources import (
    ProductManifestError,
    ProductProviderRuntimeConfigurationError,
    ProductRuntimeResources,
    _fake_quota_observer,
)
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.runtime_control import (
    BeginStop,
    RequireRecovery,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)


class ProductRuntimeGenerationError(Exception):
    """The current Product Runtime generation is fenced or cannot stop safely."""


@dataclass(frozen=True, slots=True)
class _ProductRuntimeTestComposition:
    """Private direct-construction seam for offline fake owner-composition tests."""

    pins: ProductOwnerOperationPinSet
    launch_handler: LaunchHandler
    resolution_handler: ResolutionHandler
    process_boundary_v2: ProcessBoundaryV2
    process_boundary_context: ProcessBoundaryContext
    expected_codex_settings: CodexRunnerSettings | None = None


class _ProductGenerationOperationSource:
    """Generation-owned verifier over the current control head and invocation journal."""

    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        cancellation: asyncio.Event,
    ) -> None:
        self.resources = resources
        self.owner_lock = owner_lock
        self.owner_identity = owner_identity
        self.generation = str(owner_identity.generation)
        self.cancellation = cancellation
        self._stop_committed = False
        self._stop_command_id: str | None = None
        self._recovery_recorded = False

    def _mark_stop_verified(self, command_id: str) -> None:
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        stop = getattr(head, "stop_command", None)
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or getattr(getattr(head, "owner", None), "identity", None) != self.owner_identity
            or getattr(getattr(head, "owner", None), "state", None) != "STOPPING"
            or stop is None
            or stop.outcome != "PENDING"
            or stop.command.operation != "STOP"
            or stop.command.target_generation != self.owner_identity.generation
            or stop.command.command_id != command_id
            or self.resources.control.get_command(command_id) != stop
        ):
            raise ProductRuntimeGenerationError("STOPPING transition cannot be recorded")
        self._stop_committed = True
        self._stop_command_id = command_id

    def _mark_recovery_verified(self) -> None:
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        owner = getattr(head, "owner", None)
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or owner is None
            or owner.identity != self.owner_identity
            or owner.state != "RECOVERY_REQUIRED"
            or owner.process != read_current_process_identity()
        ):
            raise ProductRuntimeGenerationError("recovery transition cannot be recorded")
        self._recovery_recorded = True

    def validate(self, binding: object, *, for_launch: bool) -> None:
        """Re-read generation authority and retained process-use evidence."""
        from agent_harness.providers.codex.recovery_capsule import (
            load_recovery_capsule,
            verify_capsule_physical_identities,
        )
        from agent_harness.runtime.product_owner_operation import _OwnerOperationBinding

        if type(binding) is not _OwnerOperationBinding:
            raise ProductRuntimeGenerationError("owner operation binding is invalid")
        if asyncio.current_task() is not binding.owner_task:
            raise ProductRuntimeGenerationError("owner operation is outside its owning task")
        if (
            binding.generation != self.generation
            or binding.pins.owner_identity != self.owner_identity
            or binding.lease._owner_task is not binding.owner_task
            or binding.lease.generation != self.generation
            or binding.lease._gate._active_lease is not binding.lease
        ):
            raise ProductRuntimeGenerationError("owner operation identity is no longer current")
        binding.task_lock.revalidate(binding.task_key)
        self.owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )
        self.resources.validate_storage()
        self.resources.revalidate_manifest()
        self.resources.revalidate_provider_runtime_configuration()
        if read_current_process_identity() != binding.pins.owner_process:
            raise ProductRuntimeGenerationError("owner process identity changed")

        head = self.resources.control.get_head()
        owner = getattr(head, "owner", None)
        pins = binding.pins
        if (
            getattr(head, "runtime_id", None) != self.owner_identity.runtime_id
            or getattr(head, "recovery_only", True)
            or owner is None
            or owner.identity != self.owner_identity
            or owner.process != pins.owner_process
            or owner.execution_basis != "CODEX_PROCESS_BOUND_V1"
            or owner.resource_digest != pins.resource_digest
            or owner.provider_recovery_capsule_digest != pins.capsule_digest
            or pins.execution_basis != "CODEX_PROCESS_BOUND_V1"
            or self.resources.provider_runtime_observation.digest != pins.settings_digest
        ):
            raise ProductRuntimeGenerationError("durable owner or provider pins changed")
        capsule = load_recovery_capsule(
            self.resources.invocations,
            self.owner_identity.runtime_id,
            self.owner_identity.generation,
            expected_sha256=pins.capsule_digest,
        )
        if capsule != pins.capsule:
            raise ProductRuntimeGenerationError("retained recovery capsule changed")
        verify_capsule_physical_identities(capsule)

        phase = getattr(owner, "state", None)
        if for_launch:
            if (
                phase != "RUNNING"
                or self.cancellation.is_set()
                or self._stop_committed
                or self._recovery_recorded
                or binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("new process-use admission is not RUNNING")
        elif phase == "RUNNING":
            if (
                self.cancellation.is_set()
                or self._stop_committed
                or self._recovery_recorded
                or binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("RUNNING phase is inconsistent with its fence")
        elif phase == "STOPPING":
            stop = getattr(head, "stop_command", None)
            if (
                not self._stop_committed
                or not self._stop_command_id
                or not self.cancellation.is_set()
                or stop is None
                or stop.outcome != "PENDING"
                or stop.command.operation != "STOP"
                or stop.command.target_generation != self.owner_identity.generation
                or stop.command.command_id != self._stop_command_id
                or self.resources.control.get_command(self._stop_command_id) != stop
                or not binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("STOPPING authority is not verified")
        elif phase == "RECOVERY_REQUIRED":
            if (
                not self._recovery_recorded
                or not self.cancellation.is_set()
                or not binding.lease._gate.admission_closed
            ):
                raise ProductRuntimeGenerationError("recovery transition is not verified")
        else:
            raise ProductRuntimeGenerationError("durable owner phase does not permit cleanup")

        evidence = binding.launch_evidence
        if evidence is not None:
            process_use_id = evidence.process_use_record.intent.process_use_id
            current = self.resources.invocations.get_process_use(process_use_id)
            if current != evidence.process_use_record:
                raise ProductRuntimeGenerationError("process-use journal evidence changed")
            evidence.validate_for(pins, binding.operation)


class ProductRuntimeGeneration:
    """Bind one already-running owner generation to all Project runners and one fence."""

    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        *,
        process_boundary: ProcessBoundary | None = None,
        cancellation: asyncio.Event | None = None,
        _test_composition: _ProductRuntimeTestComposition | None = None,
    ) -> None:
        if not isinstance(resources, ProductRuntimeResources):
            raise ProductRuntimeGenerationError("Product Runtime resources are required")
        if not isinstance(owner_lock, LocalOwnerLock):
            raise ProductRuntimeGenerationError("the held owner lock is required")
        if not isinstance(owner_identity, RuntimeOwnerIdentity):
            raise ProductRuntimeGenerationError("the claimed owner identity is required")
        if process_boundary is not None and not callable(process_boundary):
            raise ProductRuntimeGenerationError("process boundary must be callable")
        if (
            _test_composition is not None
            and type(_test_composition) is not _ProductRuntimeTestComposition
        ):
            raise ProductRuntimeGenerationError("private test composition is invalid")
        if _test_composition is not None and process_boundary is not None:
            raise ProductRuntimeGenerationError(
                "private test composition cannot install legacy process cleanup"
            )
        if owner_identity.runtime_id != resources.manifest_observation.manifest.runtime_id:
            raise ProductRuntimeGenerationError("owner Runtime identity does not match resources")
        if resources.control.mode != "PRODUCT_DISPATCH":
            raise ProductRuntimeGenerationError("Product dispatch control mode is required")

        self.resources = resources
        self._owner_lock = owner_lock
        self.owner_identity = owner_identity
        self.generation = str(owner_identity.generation)
        self.cancellation = cancellation if cancellation is not None else asyncio.Event()
        self.process_boundary = process_boundary
        self.process_use_gate = ProductProcessUseGate(self.generation)
        self._recovery_recorded = False
        self._failure: str | None = None
        self._stop_committed = False
        self._stop_command_id: str | None = None
        self._operation_source = _ProductGenerationOperationSource(
            resources, owner_lock, owner_identity, self.cancellation
        )
        self._test_composition = _test_composition
        codex_composition = (
            self._validate_test_composition(_test_composition)
            if _test_composition is not None
            else None
        )
        self._owner_operation_coordinator = (
            ProductOwnerOperationCoordinator(
                self.generation,
                _test_composition.pins,
                _test_composition.launch_handler,
                _test_composition.resolution_handler,
                generation_source=self._operation_source,
            )
            if _test_composition is not None
            else None
        )
        self._owner_loop_claim_lock = threading.Lock()
        self._owner_loop_claimed = False

        self._validate_initial_state()
        self.handoff = GenerationDispatchHandoff(
            self.generation,
            generation_is_active=self._generation_is_active,
        )
        workspaces = resources.workspace_managers
        self.bindings = tuple(
            ProductProjectBinding(
                project_id=base.project_id,
                role_id=base.role_id,
                task_store=resources.tasks,
                runner=ProductRunner(
                    state_root=resources.paths.state_root,
                    project_id=base.project_id,
                    role_id=base.role_id,
                    configuration_store=resources.configuration,
                    execution_store=resources.execution,
                    invocation_store=resources.invocations,
                    content_store=resources.artifacts,
                    task_store=resources.tasks,
                    catalog=resources.catalog,
                    workspaces=workspaces[index],
                    adapter_factory=(
                        codex_composition.adapter_factory
                        if codex_composition is not None
                        else lambda _context: FakeProviderAdapter(fixture_test_only=True)
                    ),
                    quota_observer=(
                        codex_composition.observe_quota
                        if codex_composition is not None
                        else _fake_quota_observer
                    ),
                    settings=(
                        codex_composition.runner_settings if codex_composition is not None else None
                    ),
                    process_boundary=process_boundary,
                    process_boundary_v2=(
                        self._test_boundary_for_project(base.project_id, _test_composition)
                        if _test_composition is not None
                        else None
                    ),
                    process_boundary_context=(
                        _test_composition.process_boundary_context
                        if _test_composition is not None
                        else None
                    ),
                    dispatch_handoff=self.handoff,
                    dispatch_generation=self.generation,
                    process_use_gate=self.process_use_gate,
                    process_use_generation=self.generation,
                    owner_operation_coordinator=(
                        self._owner_operation_coordinator
                        if self._test_composition is not None
                        else self._owner_operation_coordinator_for_runner()
                    ),
                ),
            )
            for index, base in enumerate(resources.bindings)
        )

    def _validate_test_composition(
        self, composition: _ProductRuntimeTestComposition
    ) -> CodexRunnerComposition:
        """Validate private test pins and derive Codex ports from current resources."""
        try:
            self._validate_owner_lock()
            self.resources.validate()
            head = self.resources.control.get_head()
            owner = getattr(head, "owner", None)
            pins = composition.pins
            if (
                type(pins) is not ProductOwnerOperationPinSet
                or owner is None
                or owner.identity != self.owner_identity
                or owner.state != "RUNNING"
                or owner.execution_basis != "CODEX_PROCESS_BOUND_V1"
                or owner.process != read_current_process_identity()
                or owner.process != pins.entries[0][2].owner_process
                or pins.entries[0][2].owner_identity != self.owner_identity
                or pins.entries[0][2].resource_digest != owner.resource_digest
                or pins.entries[0][2].settings_digest
                != self.resources.provider_runtime_observation.digest
                or owner.provider_recovery_capsule_digest != pins.entries[0][2].capsule_digest
            ):
                raise ProductRuntimeGenerationError("test composition owner pins do not match")
            capsule = load_recovery_capsule(
                self.resources.invocations,
                self.owner_identity.runtime_id,
                self.owner_identity.generation,
                expected_sha256=owner.provider_recovery_capsule_digest,
            )
            if (
                type(capsule) is not RecoveryCapsuleV2
                or capsule != pins.entries[0][2].capsule
                or capsule.provider_runtime_digest
                != self.resources.provider_runtime_observation.digest
            ):
                raise ProductRuntimeGenerationError("test composition capsule does not match")
            verify_capsule_physical_identities(capsule)
            if set((project_id, profile_id) for project_id, profile_id, _ in pins.entries) != set(
                capsule.project_profiles
            ):
                raise ProductRuntimeGenerationError("test composition membership is incomplete")
            if {project_id for project_id, _ in capsule.project_profiles} - {
                binding.project_id for binding in self.resources.bindings
            }:
                raise ProductRuntimeGenerationError("test composition Project membership changed")
            owner_lock_stat = (self.resources.paths.state_root / "runtime-owner.lock").stat()
            resource_digest = self.resources.fixed_resource_digest(
                (
                    owner_lock_stat.st_dev,
                    owner_lock_stat.st_ino,
                    owner_lock_stat.st_uid,
                    stat.S_IMODE(owner_lock_stat.st_mode),
                )
            )
            if any(
                entry[2].owner_identity != self.owner_identity
                or entry[2].owner_process != owner.process
                or entry[2].execution_basis != "CODEX_PROCESS_BOUND_V1"
                or entry[2].resource_digest != resource_digest
                or entry[2].settings_digest != self.resources.provider_runtime_observation.digest
                or entry[2].capsule != capsule
                or entry[2].capsule_digest != owner.provider_recovery_capsule_digest
                for entry in pins.entries
            ):
                raise ProductRuntimeGenerationError("test composition pins changed")
            context = composition.process_boundary_context
            if (
                type(context) is not ProcessBoundaryContext
                or context.runtime_id != self.owner_identity.runtime_id
                or context.owner_generation != self.owner_identity.generation
                or context.capsule_digest != owner.provider_recovery_capsule_digest
                or not callable(composition.process_boundary_v2)
                or not callable(composition.launch_handler)
                or not callable(composition.resolution_handler)
            ):
                raise ProductRuntimeGenerationError("test composition boundary is invalid")
            provider = self.resources.provider_runtime_observation.settings
            if provider is None or self.resources.provider_runtime_observation.digest is None:
                raise ProductRuntimeGenerationError("test Codex settings are unavailable")
            codex_settings = CodexRunnerSettings(
                codex_binary=provider.codex_binary,
                profiles_root=provider.profiles_root,
                path=provider.path,
                cli_version=provider.cli_version,
                scope=provider.scope,
                client_limits=provider.client_limits,
                process_use_capsule=capsule,
                process_use_journal=self.resources.invocations,
            )
            if (
                composition.expected_codex_settings is not None
                and composition.expected_codex_settings != codex_settings
            ):
                raise ProductRuntimeGenerationError("injected Codex settings differ from resources")
            return compose_codex_runner(codex_settings)
        except ProductRuntimeGenerationError:
            raise
        except Exception as error:
            raise ProductRuntimeGenerationError("test composition validation failed") from error

    @staticmethod
    def _test_boundary_for_project(
        project_id: str,
        composition: _ProductRuntimeTestComposition,
    ) -> ProcessBoundaryV2:
        """Keep the injected resolver typed while making positive proof impossible."""

        async def resolve(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
            if (
                type(request) is not ProcessBoundaryRequest
                or request.context != composition.process_boundary_context
                or request.provider_id != "provider.codex"
                or (request.invocation_key.scope.project_id, request.profile_id)
                not in set((project, profile) for project, profile, _ in composition.pins.entries)
                or request.invocation_key.scope.project_id != project_id
            ):
                raise ProductRuntimeGenerationError("typed test boundary request is mismatched")
            proof = await composition.process_boundary_v2(request)
            if type(proof) is not ProcessBoundaryProofV2 or proof.request != request:
                raise ProductRuntimeGenerationError("typed test boundary response is mismatched")
            return ProcessBoundaryProofV2(
                request=request,
                process_use_id=proof.process_use_id,
                unit_name=proof.unit_name,
                empty=False,
                detail="private test composition cannot establish process-bound emptiness",
            )

        return resolve

    @property
    def recovery_failure(self) -> str | None:
        return self._failure

    @property
    def stop_committed(self) -> bool:
        """Whether BEGIN_STOP committed; this class never confirms STOPPED."""
        return self._stop_committed

    def _claim_owner_loop(self) -> bool:
        """Atomically permit exactly one in-process coordinator for this generation."""
        with self._owner_loop_claim_lock:
            if self._owner_loop_claimed:
                return False
            self._owner_loop_claimed = True
            return True

    async def stop(self, command_id: str) -> None:
        """Durably apply BEGIN_STOP under the dispatch fence, then signal cancellation."""
        if self._failure is not None or self._recovery_recorded:
            raise ProductRuntimeGenerationError("generation recovery evidence is unresolved")

        async def commit() -> None:
            for _attempt in range(3):
                self._validate_owner_lock()
                self.resources.validate_storage()
                try:
                    self.resources.revalidate_manifest()
                except ProductManifestError:
                    await self._require_recovery()
                    raise ProductRuntimeGenerationError("manifest changed before STOP")
                head = self.resources.control.get_head()
                self._require_running_head(head)
                record = self.resources.control.get_command(command_id)
                if (
                    record is None
                    or record.outcome != "PENDING"
                    or record.command.operation != "STOP"
                    or record.command.target_generation != self.owner_identity.generation
                ):
                    raise ProductRuntimeGenerationError(
                        "STOP command is not pending for this generation"
                    )
                await self.process_use_gate.close_admission(self.generation)
                self._validate_owner_lock()
                self.resources.validate_storage()
                try:
                    self.resources.revalidate_manifest()
                except ProductManifestError:
                    await self._require_recovery()
                    raise ProductRuntimeGenerationError("manifest changed before STOP")
                head = self.resources.control.get_head()
                self._require_running_head(head)
                record = self.resources.control.get_command(command_id)
                if (
                    record is None
                    or record.outcome != "PENDING"
                    or record.command.operation != "STOP"
                    or record.command.target_generation != self.owner_identity.generation
                ):
                    raise ProductRuntimeGenerationError(
                        "STOP command changed before durable transition"
                    )
                self._validate_owner_lock()
                self.resources.validate_storage()
                request = RuntimeControlWriteRequest(
                    write_id=_write_id("stop"),
                    runtime_id=self.owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=BeginStop(
                        command_id=command_id,
                        owner_identity=self.owner_identity,
                    ),
                )
                try:
                    self.resources.control.apply(request)
                except RuntimeControlStoreConflict:
                    continue
                self._validate_owner_lock()
                self.resources.validate_storage()
                stopped = self.resources.control.get_head()
                if (
                    stopped.owner is None
                    or stopped.owner.identity != self.owner_identity
                    or stopped.owner.state != "STOPPING"
                    or stopped.stop_command is None
                    or stopped.stop_command.command.command_id != command_id
                ):
                    raise ProductRuntimeGenerationError("durable STOP state could not be verified")
                self._operation_source._mark_stop_verified(command_id)
                self._stop_committed = True
                self._stop_command_id = command_id
                return
            raise ProductRuntimeGenerationError("STOP control head kept changing")

        try:
            await self.handoff.stop(self.generation, commit)
        except BaseException:
            self._record_failure("durable STOP transition failed", signal_cancellation=False)
            raise
        finally:
            if self._stop_committed:
                self.cancellation.set()

    def _validate_initial_state(self) -> None:
        try:
            self._validate_owner_lock()
            self.resources.validate()
            head = self.resources.control.get_head()
            self._require_running_head(head)
        except ProductRuntimeGenerationError:
            raise
        except Exception as error:
            raise ProductRuntimeGenerationError("generation startup validation failed") from error

    async def _generation_is_active(self, generation: str) -> bool:
        if generation != self.generation:
            self.process_use_gate.fence_admission(self.generation)
            self.cancellation.set()
            return False
        if self._failure is not None or self._recovery_recorded:
            return False
        try:
            self._validate_owner_lock()
            self.resources.validate_storage()
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("owner lock or Product storage identity is uncertain")
            return False

        try:
            self.resources.revalidate_manifest()
        except ProductManifestError:
            await self._require_recovery()
            return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("manifest observation is uncertain")
            return False

        try:
            self.resources.revalidate_provider_runtime_configuration()
        except ProductProviderRuntimeConfigurationError:
            await self._require_recovery(
                "Product Runtime provider configuration changed or became invalid"
            )
            return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("provider-runtime configuration observation is uncertain")
            return False

        try:
            self._validate_owner_lock()
            self.resources.validate_storage()
            head = self.resources.control.get_head()
            if not self._is_running_head(head):
                self.process_use_gate.fence_admission(self.generation)
                self._record_failure("durable owner state is not RUNNING")
                return False
        except Exception:
            self.process_use_gate.fence_admission(self.generation)
            self._record_failure("durable owner state is uncertain")
            return False
        return True

    async def fail_closed(
        self, reason: Literal["owner loop control or scheduler state is uncertain"]
    ) -> None:
        """Close future dispatches and persist a fixed recovery reason when possible."""
        self._record_failure(reason)
        await self._require_recovery(reason)

    async def _require_recovery(
        self,
        reason: str = "Product Runtime manifest changed or became invalid",
    ) -> None:
        try:
            await self.process_use_gate.close_admission(self.generation)
            for _attempt in range(3):
                self._validate_owner_lock()
                self.resources.validate_storage()
                head = self.resources.control.get_head()
                if head.owner is None or head.owner.identity != self.owner_identity:
                    raise ProductRuntimeGenerationError("owner identity changed before recovery")
                request = RuntimeControlWriteRequest(
                    write_id=_write_id("recovery"),
                    runtime_id=self.owner_identity.runtime_id,
                    expected_revision=head.revision,
                    operation=RequireRecovery(
                        owner_identity=self.owner_identity,
                        reason=reason,
                    ),
                )
                try:
                    self.resources.control.apply(request)
                except RuntimeControlStoreConflict:
                    continue
                self._validate_owner_lock()
                self.resources.validate_storage()
                recovered = self.resources.control.get_head()
                if (
                    recovered.owner is None
                    or recovered.owner.identity != self.owner_identity
                    or recovered.owner.state != "RECOVERY_REQUIRED"
                ):
                    raise ProductRuntimeGenerationError(
                        "durable recovery state could not be verified"
                    )
                self._operation_source._mark_recovery_verified()
                self._recovery_recorded = True
                return
            raise ProductRuntimeGenerationError("recovery control head kept changing")
        except Exception:
            self._record_failure("manifest recovery transition could not be verified")
        finally:
            self.cancellation.set()

    def _is_running_head(self, head: object) -> bool:
        return bool(
            getattr(head, "runtime_id", None) == self.owner_identity.runtime_id
            and getattr(head, "recovery_only", True) is False
            and getattr(getattr(head, "owner", None), "identity", None) == self.owner_identity
            and getattr(getattr(head, "owner", None), "state", None) == "RUNNING"
            and getattr(getattr(head, "owner", None), "process", None)
            == read_current_process_identity()
        )

    def _validate_owner_lock(self) -> None:
        self._owner_lock.validate_for_root(
            self.resources.paths.state_root,
            (self.resources.root_device, self.resources.root_inode),
        )

    def _validate_owner_operation(self, binding: object, *, for_launch: bool) -> None:
        """Delegate operation validation to this generation's retained concrete source."""
        self._operation_source.validate(binding, for_launch=for_launch)

    def _owner_operation_coordinator_for_runner(
        self,
    ) -> ProductOwnerOperationCoordinator | None:
        """Refuse to expose process-use requests from the fixed fake generation."""
        self._validate_owner_lock()
        self.resources.validate_storage()
        head = self.resources.control.get_head()
        self._require_running_head(head)
        owner = getattr(head, "owner", None)
        if getattr(owner, "execution_basis", None) != "FIXED_FAKE_V1":
            raise ProductRuntimeGenerationError(
                "Product owner process-use coordination is unavailable for this basis"
            )
        return None

    def _require_running_head(self, head: object) -> None:
        if not self._is_running_head(head):
            raise ProductRuntimeGenerationError("durable owner is not RUNNING for this generation")

    def _record_failure(self, reason: str, *, signal_cancellation: bool = True) -> None:
        self._failure = self._failure or reason
        if signal_cancellation:
            self.cancellation.set()


def _write_id(prefix: str) -> str:
    return f"{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRuntimeGeneration", "ProductRuntimeGenerationError"]
