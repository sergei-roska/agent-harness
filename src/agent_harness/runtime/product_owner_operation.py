"""Task-affine Product owner mediation for one provider or quota child."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar, cast

from agent_harness.contracts.runtime import LocalProcessIdentity, RuntimeOwnerIdentity
from agent_harness.providers.codex.client import ExternalAppServerJoinReceipt
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.providers.codex.manager_context import ManagerAnchorSnapshot
from agent_harness.providers.codex.process_use import (
    CodexObservedProcessUseV2,
    CodexProcessUseIntentV2,
    decode_observed_process_use_v2,
    decode_process_use_intent_v2,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, capsule_sha256
from agent_harness.runtime.local import read_current_process_identity
from agent_harness.runtime.product_process_use_gate import ProductProcessUseLease
from agent_harness.runtime.product_process_use_pump import (
    LaunchRequest,
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestPump,
    ProductProcessUseRequestRejected,
)
from agent_harness.runtime.product_process_use_requests import (
    OwnerProcessUsePort,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.state import TaskKey
from agent_harness.state.invocations import (
    ProviderInvocationKey,
    ProviderProcessUseEvent,
    ProviderProcessUseRecord,
)

_T = TypeVar("_T")
OperationKind = Literal["TASK", "QUOTA"]
OwnerChild = Callable[[OwnerProcessUsePort], Coroutine[Any, Any, _T]]
ResolutionHandler = Callable[
    [ProcessUseResolutionRequest, ExternalAppServerJoinReceipt],
    Awaitable[ProcessUseTerminalReply | None],
]


class OwnerScopeSupervisor(Protocol):
    """Owner-held supervisor association retained beyond the child placement reply."""

    async def finish(
        self,
        request: object,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> object: ...

    async def abort(
        self,
        request: object,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> object: ...


@dataclass(frozen=True, slots=True)
class ProductOwnerOperationPins:
    """Immutable generation and provider pins retained only in owner-side state."""

    owner_identity: RuntimeOwnerIdentity
    owner_process: LocalProcessIdentity
    execution_basis: Literal["CODEX_PROCESS_BOUND_V1"]
    resource_digest: str
    provider_id: str
    profile_id: str
    settings_digest: str
    capsule: RecoveryCapsuleV2
    capsule_digest: str
    manager_anchor_identity: ManagerAnchorSnapshot

    def __post_init__(self) -> None:
        if type(self.owner_identity) is not RuntimeOwnerIdentity:
            raise ProductOwnerOperationError("operation pins require an exact owner identity")
        if type(self.owner_process) is not LocalProcessIdentity:
            raise ProductOwnerOperationError("operation pins require an exact owner process")
        if self.execution_basis != "CODEX_PROCESS_BOUND_V1":
            raise ProductOwnerOperationError("operation pins require the process-bound basis")
        if type(self.capsule) is not RecoveryCapsuleV2:
            raise ProductOwnerOperationError("operation pins require an exact V2 capsule")
        if self.owner_identity.generation != self.capsule.candidate_generation or (
            self.owner_identity.runtime_id != self.capsule.runtime_id
        ):
            raise ProductOwnerOperationError("owner identity differs from its recovery capsule")
        if self.capsule_digest != capsule_sha256(self.capsule):
            raise ProductOwnerOperationError("recovery capsule digest does not match its bytes")
        for label, value in (
            ("resource", self.resource_digest),
            ("settings", self.settings_digest),
        ):
            if (
                type(value) is not str
                or len(value) != 64
                or any(character not in "0123456789abcdef" for character in value)
            ):
                raise ProductOwnerOperationError(f"{label} digest is invalid")
        if self.provider_id != "provider.codex":
            raise ProductOwnerOperationError("operation pins name an unsupported provider")
        profile = next(
            (item for item in self.capsule.profiles if item.profile_id == self.profile_id), None
        )
        if profile is None:
            raise ProductOwnerOperationError("operation profile is absent from the capsule")
        if type(self.manager_anchor_identity) is not ManagerAnchorSnapshot:
            raise ProductOwnerOperationError("manager-anchor identity is not a captured snapshot")


@dataclass(frozen=True, slots=True)
class OwnerOperationLaunchEvidence:
    """Owner-only launcher result with durable intent and exact OBSERVED readback."""

    placement: ProcessUseLaunchPlacement
    supervisor: OwnerScopeSupervisor
    supervisor_request_id: str
    supervisor_result_id: str
    typed_intent: CodexProcessUseIntentV2
    process_use_record: ProviderProcessUseRecord
    observed: CodexObservedProcessUseV2
    observed_event: ProviderProcessUseEvent
    manager_anchor_identity: ManagerAnchorSnapshot

    def __post_init__(self) -> None:
        if type(self.placement) is not ProcessUseLaunchPlacement:
            raise ProductOwnerOperationError("owner launch evidence requires a typed placement")
        if not callable(getattr(self.supervisor, "finish", None)) or not callable(
            getattr(self.supervisor, "abort", None)
        ):
            raise ProductOwnerOperationError("owner launch evidence lacks its supervisor")
        if (
            self.supervisor_request_id != self.placement.request_id
            or self.supervisor_result_id != self.placement.result_id
        ):
            raise ProductOwnerOperationError("supervisor association differs from placement")
        if type(self.process_use_record) is not ProviderProcessUseRecord:
            raise ProductOwnerOperationError("owner launch evidence lacks durable intent readback")
        if type(self.observed_event) is not ProviderProcessUseEvent:
            raise ProductOwnerOperationError("owner launch evidence lacks an OBSERVED event")
        if self.observed_event.event_kind != "OBSERVED" or self.observed_event.sequence != 1:
            raise ProductOwnerOperationError(
                "owner launch evidence is not the first OBSERVED event"
            )
        if self.process_use_record.events != (self.observed_event,):
            raise ProductOwnerOperationError("owner launch evidence differs from journal readback")

    def validate_for(
        self,
        pins: ProductOwnerOperationPins,
        operation: TaskOwnerOperation | QuotaOwnerOperation,
    ) -> None:
        parent = self.process_use_record.intent
        if (
            parent.runtime_id != pins.owner_identity.runtime_id
            or parent.owner_generation != pins.owner_identity.generation
            or parent.capsule_digest != pins.capsule_digest
            or parent.provider_id != pins.provider_id
            or parent.profile_id != pins.profile_id
            or self.process_use_record.intent_digest
            != hashlib.sha256(parent.intent_payload).hexdigest()
        ):
            raise ProductOwnerOperationError("durable process-use intent differs from owner pins")
        typed = decode_process_use_intent_v2(parent.intent_payload, parent, pins.capsule)
        if typed != self.typed_intent:
            raise ProductOwnerOperationError("typed intent differs from durable intent readback")
        if isinstance(operation, TaskOwnerOperation):
            if getattr(typed, "purpose", None) != "TASK_ATTEMPT" or (
                getattr(typed, "invocation_key", None) != operation.invocation_key
            ):
                raise ProductOwnerOperationError("intent differs from the bound Task operation")
        elif getattr(typed, "purpose", None) != "QUOTA_OBSERVATION" or (
            getattr(typed, "quota_observation_id", None) != operation.observation_id
        ):
            raise ProductOwnerOperationError("intent differs from the bound quota observation")
        if getattr(typed, "profile_id", None) != operation.profile_id:
            raise ProductOwnerOperationError("intent profile differs from the operation")
        if (
            self.observed_event.process_use_id != parent.process_use_id
            or self.observed_event.event_digest
            != hashlib.sha256(self.observed_event.event_payload).hexdigest()
        ):
            raise ProductOwnerOperationError("OBSERVED event identity differs from its intent")
        observed = decode_observed_process_use_v2(
            self.observed_event.event_payload, parent, typed, pins.capsule
        )
        if observed != self.observed:
            raise ProductOwnerOperationError("typed OBSERVED differs from journal readback")
        if self.manager_anchor_identity.model_dump(exclude={"observed_at"}) != (
            pins.manager_anchor_identity.model_dump(exclude={"observed_at"})
        ):
            raise ProductOwnerOperationError("manager-anchor identity changed during launch")


LaunchHandler = Callable[[LaunchRequest, ProfileLock], Awaitable[OwnerOperationLaunchEvidence]]


class ProductOwnerOperationError(Exception):
    """A Product owner operation does not match its held Task/lease context."""


@dataclass(frozen=True, slots=True)
class TaskOwnerOperation:
    """One exact provider invocation registered to the enclosing Product Task."""

    task_key: TaskKey
    invocation_key: ProviderInvocationKey
    attempt_id: str
    plan_digest: str
    profile_id: str

    def __post_init__(self) -> None:
        if type(self.task_key) is not TaskKey:
            raise ProductOwnerOperationError("Task operation requires an exact TaskKey")
        if type(self.invocation_key) is not ProviderInvocationKey:
            raise ProductOwnerOperationError("Task operation requires an exact invocation key")
        if self.invocation_key.scope.project_id != self.task_key.project_id or (
            self.invocation_key.scope.task_id != self.task_key.task_id
        ):
            raise ProductOwnerOperationError("invocation scope differs from its Task lock")
        if self.attempt_id != self.invocation_key.attempt_id:
            raise ProductOwnerOperationError("Attempt differs from its invocation key")
        if not self.plan_digest or not self.profile_id:
            raise ProductOwnerOperationError("Task operation pins are incomplete")


@dataclass(frozen=True, slots=True)
class QuotaOwnerOperation:
    """One quota observation registered to the exact enclosing Task visit."""

    task_key: TaskKey
    observation_id: str
    profile_id: str

    def __post_init__(self) -> None:
        if type(self.task_key) is not TaskKey:
            raise ProductOwnerOperationError("quota operation requires an exact TaskKey")
        if not self.observation_id or not self.profile_id:
            raise ProductOwnerOperationError("quota operation identity is incomplete")


@dataclass(slots=True)
class _OwnerOperationBinding:
    owner_task: asyncio.Task[Any]
    task_key: TaskKey
    task_lock: Any
    lease: ProductProcessUseLease
    generation: str
    pins: ProductOwnerOperationPins
    kind: OperationKind
    operation: TaskOwnerOperation | QuotaOwnerOperation
    launch_request: LaunchRequest | None = None
    placement: ProcessUseLaunchPlacement | None = None
    launch_evidence: OwnerOperationLaunchEvidence | None = None
    session_join: ExternalAppServerJoinReceipt | None = None
    terminal_reply: ProcessUseTerminalReply | None = None
    unresolved: bool = False


class _ChildRequestPort:
    """Narrow facade with only a per-run data-only request channel."""

    __slots__ = ("_channel",)

    def __init__(self) -> None:
        self._channel: Any | None = None

    def _bind(self, channel: Any) -> None:
        if self._channel is not None:
            raise ProductOwnerOperationError("owner request channel is already active")
        self._channel = channel

    def _unbind(self, channel: Any) -> None:
        if self._channel is channel:
            self._channel = None

    def _require_channel(self) -> Any:
        if self._channel is None:
            raise ProductOwnerOperationError("owner request channel is not active")
        return self._channel

    async def request_launch(
        self,
        request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
        *,
        lock_source: ProfileLock,
    ) -> ProcessUseLaunchPlacement:
        channel = self._require_channel()
        return cast(
            ProcessUseLaunchPlacement,
            await channel.request_launch(request, lock_source=lock_source),
        )

    async def request_resolution(
        self,
        request: ProcessUseResolutionRequest,
        *,
        session_join: ExternalAppServerJoinReceipt,
    ) -> ProcessUseTerminalReply:
        channel = self._require_channel()
        return cast(
            ProcessUseTerminalReply,
            await channel.request_resolution(request, session_join=session_join),
        )


class ProductOwnerOperationCoordinator:
    """Create owner-only bindings and route child protocol through one inline pump."""

    def __init__(
        self,
        generation: str,
        pins: ProductOwnerOperationPins,
        launch_handler: LaunchHandler,
        resolution_handler: ResolutionHandler,
    ) -> None:
        if type(generation) is not str or not generation:
            raise ProductOwnerOperationError("generation identity is required")
        if not callable(launch_handler) or not callable(resolution_handler):
            raise ProductOwnerOperationError("owner routing handlers are required")
        if type(pins) is not ProductOwnerOperationPins:
            raise ProductOwnerOperationError("owner operation requires exact immutable pins")
        if str(pins.owner_identity.generation) != generation:
            raise ProductOwnerOperationError("owner pins belong to another generation")
        self._generation = generation
        self._pins = pins
        self._launch_handler = launch_handler
        self._resolution_handler = resolution_handler
        self._port = _ChildRequestPort()
        self._run_lock = asyncio.Lock()

    @property
    def generation(self) -> str:
        return self._generation

    @property
    def port(self) -> OwnerProcessUsePort:
        """Return the child request facade; it cannot access the retained binding."""
        return cast(OwnerProcessUsePort, self._port)

    async def run_task(
        self,
        operation: TaskOwnerOperation,
        *,
        task_lock: Any,
        lease: ProductProcessUseLease,
        child: OwnerChild[_T],
    ) -> _T:
        async with self._run_lock:
            return await self._run(
                operation.task_key,
                "TASK",
                operation,
                task_lock=task_lock,
                lease=lease,
                child=child,
            )

    async def run_quota(
        self,
        operation: QuotaOwnerOperation,
        *,
        task_lock: Any,
        lease: ProductProcessUseLease,
        child: OwnerChild[_T],
    ) -> _T:
        async with self._run_lock:
            return await self._run(
                operation.task_key,
                "QUOTA",
                operation,
                task_lock=task_lock,
                lease=lease,
                child=child,
            )

    async def _run(
        self,
        key: TaskKey,
        kind: OperationKind,
        operation: TaskOwnerOperation | QuotaOwnerOperation,
        *,
        task_lock: Any,
        lease: ProductProcessUseLease,
        child: OwnerChild[_T],
    ) -> _T:
        owner = asyncio.current_task()
        if owner is None or lease._owner_task is not owner:
            raise ProductOwnerOperationError("lease and operation must share the owner task")
        if lease.generation != self._generation:
            raise ProductOwnerOperationError("lease belongs to another generation")
        if self._pins.execution_basis != "CODEX_PROCESS_BOUND_V1":
            raise ProductOwnerOperationError("fixed-fake owners cannot request Codex process use")
        if operation.task_key != key:
            raise ProductOwnerOperationError("operation Task differs from the held Task lock")
        if operation.profile_id != self._pins.profile_id:
            raise ProductOwnerOperationError("operation profile differs from owner pins")
        if read_current_process_identity() != self._pins.owner_process:
            raise ProductOwnerOperationError("owner process identity changed")
        if type(operation) is not (TaskOwnerOperation if kind == "TASK" else QuotaOwnerOperation):
            raise ProductOwnerOperationError("operation kind does not match its binding")
        task_lock.revalidate(key)
        binding = _OwnerOperationBinding(
            owner_task=owner,
            task_key=key.model_copy(deep=True),
            task_lock=task_lock,
            lease=lease,
            generation=self._generation,
            pins=self._pins,
            kind=kind,
            operation=operation,
        )

        async def launch(
            request: LaunchRequest, lock_source: ProfileLock
        ) -> ProcessUseLaunchPlacement:
            self._require_owner_binding(binding)
            if binding.launch_request is not None:
                raise ProductOwnerOperationError("operation already has a launch request")
            handler_entered = False
            try:
                async with lease.admission(self._generation):
                    task_lock.revalidate(key)
                    try:
                        self._validate_launch(binding, request, lock_source)
                    except ProductOwnerOperationError as error:
                        raise ProductProcessUseRequestRejected(str(error)) from error
                    binding.launch_request = request
                    handler_entered = True
                    evidence = await self._launch_handler(request, lock_source)
                    task_lock.revalidate(key)
                    if type(evidence) is not OwnerOperationLaunchEvidence or (
                        evidence.placement.request_id != request.request_id
                    ):
                        raise ProductOwnerOperationError(
                            "owner launch evidence differs from its request"
                        )
                    evidence.validate_for(binding.pins, binding.operation)
            except ProductProcessUseRequestRejected:
                raise
            except asyncio.CancelledError as error:
                if not handler_entered:
                    raise ProductProcessUseRequestCancelled from error
                binding.unresolved = True
                raise
            except BaseException as error:
                if not handler_entered:
                    raise ProductProcessUseRequestRejected(
                        "launch admission or preflight was refused"
                    ) from error
                binding.unresolved = True
                raise
            binding.launch_evidence = evidence
            placement = evidence.placement
            binding.placement = placement
            return placement

        async def resolve(
            request: ProcessUseResolutionRequest,
            receipt: ExternalAppServerJoinReceipt,
        ) -> ProcessUseTerminalReply | None:
            self._require_owner_binding(binding)
            placement = binding.placement
            if (
                placement is None
                or request.request_id != placement.request_id
                or (request.result_id != placement.result_id)
            ):
                binding.unresolved = True
                raise ProductOwnerOperationError("resolution differs from retained placement")
            if binding.terminal_reply is not None:
                if binding.terminal_reply.request_id != request.request_id or (
                    binding.terminal_reply.result_id != request.result_id
                ):
                    raise ProductOwnerOperationError("operation has a conflicting resolution")
                return binding.terminal_reply
            binding.session_join = receipt
            try:
                reply = await self._resolution_handler(request, receipt)
            except BaseException:
                binding.unresolved = True
                raise
            if reply is None:
                binding.unresolved = True
                return None
            if type(reply) is not ProcessUseTerminalReply or (
                reply.request_id != placement.request_id or reply.result_id != placement.result_id
            ):
                binding.unresolved = True
                raise ProductOwnerOperationError("terminal reply differs from retained placement")
            binding.terminal_reply = reply
            binding.unresolved = False
            return reply

        pump = ProductProcessUseRequestPump(
            request_kind=kind,
            launch_handler=launch,
            resolution_handler=resolve,
            retain_unresolved=True,
        )

        async def with_channel(channel: Any) -> _T:
            self._port._bind(channel)
            try:
                return await child(self.port)
            finally:
                self._port._unbind(channel)

        return await pump.run_with_port(with_channel)

    def _require_owner_binding(self, binding: _OwnerOperationBinding) -> None:
        if asyncio.current_task() is not binding.owner_task:
            raise ProductOwnerOperationError("only the owning Product task may route requests")
        binding.task_lock.revalidate(binding.task_key)
        if binding.lease._owner_task is not binding.owner_task or (
            binding.lease.generation != binding.generation
        ):
            raise ProductOwnerOperationError("operation lease identity changed")

    @staticmethod
    def _validate_launch(
        binding: _OwnerOperationBinding,
        request: LaunchRequest,
        lock_source: ProfileLock,
    ) -> None:
        operation = binding.operation
        if binding.kind == "TASK":
            if type(request) is not TaskProcessUseLaunchRequest or not isinstance(
                operation, TaskOwnerOperation
            ):
                raise ProductOwnerOperationError("Task binding received a non-Task launch")
            if (
                request.invocation_key != operation.invocation_key
                or request.attempt_id != operation.attempt_id
                or request.plan_digest != operation.plan_digest
                or request.profile_id != operation.profile_id
                or request.invocation_key.scope.project_id != binding.task_key.project_id
                or request.invocation_key.scope.task_id != binding.task_key.task_id
            ):
                raise ProductOwnerOperationError("Task launch differs from its owner binding")
        elif type(request) is QuotaProcessUseLaunchRequest and isinstance(
            operation, QuotaOwnerOperation
        ):
            if request.observation_id != operation.observation_id or (
                request.profile_id != operation.profile_id
            ):
                raise ProductOwnerOperationError("quota launch differs from its Task registration")
        else:
            raise ProductOwnerOperationError("quota binding received a non-quota launch")
        if (
            request.runtime_id != binding.pins.owner_identity.runtime_id
            or request.generation_id != binding.generation
            or request.capsule_digest != binding.pins.capsule_digest
            or request.provider_id != binding.pins.provider_id
            or request.profile_id != binding.pins.profile_id
            or request.settings_digest != binding.pins.settings_digest
        ):
            raise ProductOwnerOperationError("launch request differs from retained owner pins")
        profile = next(
            (
                item
                for item in binding.pins.capsule.profiles
                if item.profile_id == binding.pins.profile_id
            ),
            None,
        )
        if profile is None:
            raise ProductOwnerOperationError("owner profile is absent from the capsule")
        lock_identity = profile.lock
        request_lock = request.profile_lock
        if (
            request_lock.device != lock_identity.device
            or request_lock.inode != lock_identity.inode
            or request_lock.uid != lock_identity.owner_uid
            or request_lock.mode != lock_identity.mode
            or request_lock.file_type != stat.S_IFREG
            or request_lock.link_count != 1
        ):
            raise ProductOwnerOperationError("request profile lock differs from the capsule")
        try:
            if (
                type(lock_source) is not ProfileLock
                or not lock_source.held
                or lock_source.profile_id != profile.profile_id
                or lock_source.path != Path(profile.lock.path)
            ):
                raise ProductOwnerOperationError("held profile lock differs from the capsule")
            lock_source.validate_for_supervisor()
            held = os.fstat(lock_source.fd)
        except (OSError, ValueError) as error:
            raise ProductOwnerOperationError("held profile lock is not valid") from error
        if (
            held.st_dev != lock_identity.device
            or held.st_ino != lock_identity.inode
            or held.st_uid != lock_identity.owner_uid
            or stat.S_IMODE(held.st_mode) != lock_identity.mode
            or stat.S_IFMT(held.st_mode) != stat.S_IFREG
            or held.st_nlink != 1
        ):
            raise ProductOwnerOperationError("held profile lock identity differs from capsule")


__all__ = [
    "OwnerOperationLaunchEvidence",
    "ProductOwnerOperationCoordinator",
    "ProductOwnerOperationError",
    "ProductOwnerOperationPins",
    "QuotaOwnerOperation",
    "TaskOwnerOperation",
]
