"""Generation-scoped offline Product Runtime dispatch and STOP fence."""

from __future__ import annotations

import asyncio
import threading
import uuid
from typing import Literal

from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import ProcessBoundary
from agent_harness.providers import FakeProviderAdapter
from agent_harness.runtime.local import LocalOwnerLock, read_current_process_identity
from agent_harness.runtime.product_owner_operation import ProductOwnerOperationCoordinator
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
    ) -> None:
        if not isinstance(resources, ProductRuntimeResources):
            raise ProductRuntimeGenerationError("Product Runtime resources are required")
        if not isinstance(owner_lock, LocalOwnerLock):
            raise ProductRuntimeGenerationError("the held owner lock is required")
        if not isinstance(owner_identity, RuntimeOwnerIdentity):
            raise ProductRuntimeGenerationError("the claimed owner identity is required")
        if process_boundary is not None and not callable(process_boundary):
            raise ProductRuntimeGenerationError("process boundary must be callable")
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
                    adapter_factory=lambda _context: FakeProviderAdapter(fixture_test_only=True),
                    quota_observer=_fake_quota_observer,
                    process_boundary=process_boundary,
                    dispatch_handoff=self.handoff,
                    dispatch_generation=self.generation,
                    process_use_gate=self.process_use_gate,
                    process_use_generation=self.generation,
                    owner_operation_coordinator=self._owner_operation_coordinator_for_runner(),
                ),
            )
            for index, base in enumerate(resources.bindings)
        )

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
                self._stop_committed = True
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
