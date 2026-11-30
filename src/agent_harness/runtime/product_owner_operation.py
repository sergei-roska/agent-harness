"""Task-affine Product owner mediation for one provider or quota child."""

from __future__ import annotations

import asyncio
import hashlib
import os
import stat
import weakref
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar, cast

from agent_harness.contracts.runtime import LocalProcessIdentity, RuntimeOwnerIdentity
from agent_harness.providers.codex.cgroup_v2 import (
    CgroupV2SubtreeSnapshot,
    observe_cgroup_v2_subtree_snapshot,
)
from agent_harness.providers.codex.client import (
    ExternalAppServerJoinReceipt,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.credential_eligibility import (
    CredentialNotEligibleError,
    require_eligible_credential,
)
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PinnedManagerAnchor,
    pinned_manager_anchor,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_use import (
    CgroupSubtreeAbsent,
    CgroupSubtreePopulatedEmpty,
    CodexObservedProcessUseV2,
    CodexProcessUseIntentV2,
    QuotaObservationProcessUseIntentV2,
    TaskAttemptProcessUseIntentV2,
    UnitAbsentObservation,
    UnitObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
    decode_observed_process_use_v2,
    decode_process_use_intent_v2,
    expected_unit_description,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2, capsule_sha256
from agent_harness.providers.codex.unit_observer import observe_exact_unit
from agent_harness.runtime.local import read_current_process_identity
from agent_harness.runtime.product_process_use_gate import ProductProcessUseLease
from agent_harness.runtime.product_process_use_pump import (
    LaunchRequest,
    ProductProcessUsePumpUnresolved,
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
OwnerVisitFinalizer = Callable[[], Awaitable[None]]


class OwnerScopeSupervisor(Protocol):
    """Owner-held supervisor association retained beyond the child placement reply."""

    async def finish(
        self,
        request: Any,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> object: ...

    async def abort(
        self,
        request: Any,
        *,
        session_join: ExternalAppServerJoinReceipt | None = None,
    ) -> object: ...

    async def wait_for_process_exit(self) -> bool: ...

    async def close_output_endpoints_after_proven_empty(self, ticket: object) -> bool: ...

    def release_after_proven_empty(self, ticket: object) -> None: ...


@dataclass(frozen=True, slots=True)
class ProductOwnerOperationPins:
    """Immutable generation and provider pins retained only in owner-side state."""

    owner_identity: RuntimeOwnerIdentity
    owner_process: LocalProcessIdentity
    execution_basis: Literal["CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"]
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
        if self.execution_basis not in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ):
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
class ProductOwnerOperationPinSet:
    """Immutable pins selected by exact Project and profile within one generation."""

    entries: tuple[tuple[str, str, ProductOwnerOperationPins], ...]

    def __post_init__(self) -> None:
        if type(self.entries) is not tuple or not self.entries:
            raise ProductOwnerOperationError("operation pin set requires immutable entries")
        seen: set[tuple[str, str]] = set()
        common: ProductOwnerOperationPins | None = None
        for entry in self.entries:
            if type(entry) is not tuple or len(entry) != 3:
                raise ProductOwnerOperationError("operation pin-set entry is invalid")
            project_id, profile_id, pins = entry
            if (
                type(project_id) is not str
                or not project_id
                or type(profile_id) is not str
                or not profile_id
                or type(pins) is not ProductOwnerOperationPins
            ):
                raise ProductOwnerOperationError("operation pin-set entry is incomplete")
            key = (project_id, profile_id)
            if key in seen:
                raise ProductOwnerOperationError("operation pin set contains a duplicate key")
            seen.add(key)
            if pins.profile_id != profile_id:
                raise ProductOwnerOperationError("operation pin-set profile differs from its key")
            if key not in pins.capsule.project_profiles:
                raise ProductOwnerOperationError("operation pin-set key is absent from its capsule")
            if common is None:
                common = pins
            elif (
                pins.owner_identity != common.owner_identity
                or pins.owner_process != common.owner_process
                or pins.execution_basis != common.execution_basis
                or pins.resource_digest != common.resource_digest
                or pins.settings_digest != common.settings_digest
                or pins.provider_id != common.provider_id
                or pins.capsule is not common.capsule
                or pins.capsule_digest != common.capsule_digest
            ):
                raise ProductOwnerOperationError("operation pin set mixes generation identities")
        assert common is not None
        if seen != set(common.capsule.project_profiles):
            raise ProductOwnerOperationError(
                "operation pin set omits capsule Project/profile entries"
            )

    def resolve(self, project_id: str, profile_id: str) -> ProductOwnerOperationPins:
        for entry_project, entry_profile, pins in self.entries:
            if entry_project == project_id and entry_profile == profile_id:
                return pins
        raise ProductOwnerOperationError("operation Project/profile is absent from owner pins")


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
        if not same_retained_manager_identity(
            self.manager_anchor_identity, pins.manager_anchor_identity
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
    profile_lock: ProfileLock | None = None
    launch_request: LaunchRequest | None = None
    placement: ProcessUseLaunchPlacement | None = None
    launch_evidence: OwnerOperationLaunchEvidence | None = None
    session_join: ExternalAppServerJoinReceipt | None = None
    resolution_request: ProcessUseResolutionRequest | None = None
    terminal_reply: ProcessUseTerminalReply | None = None
    unresolved: bool = False
    cleanup_attempted: bool = False
    stop_attempted: bool = False
    scope_empty_proven: bool = False
    cleanup_guard: Any | None = None
    stop_result: object | None = None
    manager_anchor: PinnedManagerAnchor | None = None
    manager_anchor_context: Any | None = None


class _VerifiedOwnerScopeEmpty:
    __slots__ = ("__weakref__",)


_VERIFIED_OWNER_SCOPE_EMPTY: weakref.WeakKeyDictionary[
    _VerifiedOwnerScopeEmpty,
    tuple[_OwnerOperationBinding, ProcessUseResolutionRequest, ExternalAppServerJoinReceipt],
] = weakref.WeakKeyDictionary()


def _is_owner_verified_scope_empty(
    proof: object,
    supervisor: object,
    request: ProcessUseResolutionRequest,
    receipt: ExternalAppServerJoinReceipt,
) -> bool:
    if type(proof) is not _VerifiedOwnerScopeEmpty:
        return False
    facts = _VERIFIED_OWNER_SCOPE_EMPTY.get(proof)
    return bool(
        facts is not None
        and facts[0].launch_evidence is not None
        and facts[0].launch_evidence.supervisor is supervisor
        and facts[0].resolution_request == request
        and facts[0].session_join is receipt
        and facts[0].cleanup_attempted
        and facts[0].scope_empty_proven
        and facts[0].cleanup_guard is not None
        and _is_owner_issued_active_cleanup_guard(facts[0].cleanup_guard)
        and facts[0].cleanup_guard._binding is facts[0]
        and facts[1] == request
        and facts[2] is receipt
    )


class _ProductOwnerActiveCleanupGuard:
    """Coordinator-issued authority for one retained owner operation and exact anchor."""

    __slots__ = ("_coordinator", "_binding", "__weakref__")

    def __init__(
        self,
        coordinator: ProductOwnerOperationCoordinator,
        binding: _OwnerOperationBinding,
    ):
        self._coordinator = coordinator
        self._binding = binding

    def _evidence(self) -> OwnerOperationLaunchEvidence:
        evidence = self._binding.launch_evidence
        if evidence is None or self._binding.placement is None:
            raise ProductOwnerOperationError("active cleanup requires verified OBSERVED evidence")
        return evidence

    async def revalidate(self, anchor: PinnedManagerAnchor) -> None:
        binding = self._binding
        self._coordinator._require_owner_binding(binding)
        evidence = self._evidence()
        if type(anchor) is not PinnedManagerAnchor:
            raise ProductOwnerOperationError("active cleanup requires a pinned manager anchor")
        if anchor.capsule_digest != binding.pins.capsule_digest or (
            not same_retained_manager_identity(anchor.before, binding.pins.manager_anchor_identity)
        ):
            raise ProductOwnerOperationError("live manager anchor differs from retained identity")
        lock_source = binding.profile_lock
        request = binding.launch_request
        if lock_source is None or request is None:
            raise ProductOwnerOperationError("active cleanup lost its held profile lock")
        self._coordinator._validate_launch(binding, request, lock_source)
        evidence.validate_for(binding.pins, binding.operation)
        source = self._coordinator._generation_source
        if source is None:
            raise ProductOwnerOperationError("generation-owned phase source is unavailable")
        try:
            await anchor.revalidate()
            self._coordinator._require_owner_binding(binding)
            self._coordinator._validate_launch(binding, request, lock_source)
            evidence.validate_for(binding.pins, binding.operation)
            source.validate(binding, for_launch=False)
        except Exception as error:
            raise ProductOwnerOperationError(
                "active cleanup authority revalidation failed"
            ) from error

    def _stop_facts(
        self,
    ) -> tuple[OwnerOperationLaunchEvidence, ProductOwnerOperationPins]:
        self._coordinator._require_owner_binding(self._binding)
        return self._evidence(), self._binding.pins

    def _mark_stop_attempted(self) -> None:
        binding = self._binding
        self._coordinator._require_owner_binding(binding)
        source = self._coordinator._generation_source
        if source is None:
            raise ProductOwnerOperationError("generation-owned phase source is unavailable")
        lock_source = binding.profile_lock
        request = binding.launch_request
        if lock_source is None or request is None:
            raise ProductOwnerOperationError("active cleanup lost its held profile lock")
        try:
            self._coordinator._validate_launch(binding, request, lock_source)
            source.validate(binding, for_launch=False)
        except Exception as error:
            raise ProductOwnerOperationError(
                "generation phase changed before exact stop"
            ) from error
        if binding.stop_attempted:
            raise ProductOwnerOperationError("exact-unit stop is one-shot for this binding")
        binding.stop_attempted = True
        binding.unresolved = True


_ACTIVE_CLEANUP_GUARDS: weakref.WeakSet[_ProductOwnerActiveCleanupGuard] = weakref.WeakSet()


def _is_owner_issued_active_cleanup_guard(value: object) -> bool:
    return type(value) is _ProductOwnerActiveCleanupGuard and value in _ACTIVE_CLEANUP_GUARDS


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
        pins: ProductOwnerOperationPins | ProductOwnerOperationPinSet,
        launch_handler: LaunchHandler,
        resolution_handler: ResolutionHandler,
        *,
        generation_source: object | None = None,
        offline_composition: object | None = None,
    ) -> None:
        if type(generation) is not str or not generation:
            raise ProductOwnerOperationError("generation identity is required")
        if not callable(launch_handler) or not callable(resolution_handler):
            raise ProductOwnerOperationError("owner routing handlers are required")
        if type(pins) not in (ProductOwnerOperationPins, ProductOwnerOperationPinSet):
            raise ProductOwnerOperationError("owner operation requires exact immutable pins")
        owner_pins = pins if isinstance(pins, ProductOwnerOperationPins) else pins.entries[0][2]
        if str(owner_pins.owner_identity.generation) != generation:
            raise ProductOwnerOperationError("owner pins belong to another generation")
        self._generation = generation
        self._pins = pins
        self._launch_handler = launch_handler
        self._resolution_handler = resolution_handler
        if generation_source is not None:
            from agent_harness.runtime.product_generation import _ProductGenerationOperationSource

            if type(generation_source) is not _ProductGenerationOperationSource:
                raise ProductOwnerOperationError(
                    "active cleanup requires the concrete Product generation source"
                )
            if generation_source.generation != generation:
                raise ProductOwnerOperationError("generation source differs from coordinator")
        self._generation_source = generation_source
        if offline_composition is not None:
            from agent_harness.runtime.product_live_composition import (
                ProductLiveCodexComposition,
            )
            from agent_harness.runtime.product_offline_composition import (
                ProductOfflineComposition,
            )
            from agent_harness.runtime.product_systemd_fake_composition import (
                ProductSystemdFakeComposition,
            )

            if type(offline_composition) not in (
                ProductOfflineComposition,
                ProductSystemdFakeComposition,
                ProductLiveCodexComposition,
            ):
                raise ProductOwnerOperationError("offline process-use composition is invalid")
        self._offline_composition = offline_composition
        from agent_harness.runtime.product_offline_composition import ProductOfflineComposition

        self._fake_composition = (
            offline_composition if type(offline_composition) is ProductOfflineComposition else None
        )
        self._fake_composition_selected = self._fake_composition is not None
        if offline_composition is not None:
            expected_basis = (
                "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
                if type(offline_composition) is ProductSystemdFakeComposition
                else "CODEX_PROCESS_BOUND_V1"
            )
            pins_to_check = pins.entries if type(pins) is ProductOwnerOperationPinSet else ()
            selected_pins = (
                tuple(item[2] for item in pins_to_check) if pins_to_check else (owner_pins,)
            )
            if any(pin.execution_basis != expected_basis for pin in selected_pins):
                raise ProductOwnerOperationError(
                    "composition differs from retained execution basis"
                )
        self._active_binding: _OwnerOperationBinding | None = None
        self._completed_task_cleanup: _OwnerOperationBinding | None = None
        self._owner_visit_finalizers: list[
            tuple[TaskKey, Any, ProductProcessUseLease, OwnerVisitFinalizer]
        ] = []
        self._port = _ChildRequestPort()
        self._run_lock = asyncio.Lock()

    @property
    def generation(self) -> str:
        return self._generation

    def _issue_active_cleanup_guard(self) -> _ProductOwnerActiveCleanupGuard:
        """Issue internal stop authority only for the current owner-held OBSERVED binding."""
        binding = self._active_binding
        if binding is None:
            raise ProductOwnerOperationError("there is no active owner operation")
        self._require_owner_binding(binding)
        if self._generation_source is None:
            raise ProductOwnerOperationError("generation-owned phase source is unavailable")
        evidence = binding.launch_evidence
        if evidence is None or binding.placement is None:
            raise ProductOwnerOperationError("active cleanup requires exact OBSERVED evidence")
        if binding.terminal_reply is not None:
            raise ProductOwnerOperationError("active cleanup cannot follow a terminal reply")
        request = binding.resolution_request
        receipt = binding.session_join
        if (
            request is None
            or receipt is None
            or request.request_id != binding.placement.request_id
            or request.result_id != binding.placement.result_id
            or evidence.placement.streams is not binding.placement.streams
            or not external_session_join_receipt_matches(binding.placement.streams, receipt)
        ):
            raise ProductOwnerOperationError(
                "active cleanup requires the exact joined placement resolution"
            )
        if binding.cleanup_attempted or binding.stop_attempted:
            raise ProductOwnerOperationError("active cleanup was already attempted")
        try:
            self._generation_source.validate(binding, for_launch=False)
        except Exception as error:
            raise ProductOwnerOperationError("generation phase does not permit cleanup") from error
        guard = _ProductOwnerActiveCleanupGuard(self, binding)
        _ACTIVE_CLEANUP_GUARDS.add(guard)
        binding.cleanup_guard = guard
        return guard

    def _deliver_terminal_reply(
        self,
        binding: _OwnerOperationBinding,
        reply: ProcessUseTerminalReply,
        *,
        proof: object | None = None,
    ) -> ProcessUseTerminalReply | None:
        if self._generation_source is not None:
            if type(proof) is not _VerifiedOwnerScopeEmpty:
                binding.unresolved = True
                return None
            facts = _VERIFIED_OWNER_SCOPE_EMPTY.pop(proof, None)
            if (
                facts is None
                or facts[0] is not binding
                or binding.resolution_request != facts[1]
                or binding.session_join is not facts[2]
                or reply.request_id != facts[1].request_id
                or reply.result_id != facts[1].result_id
            ):
                binding.unresolved = True
                return None
        if binding.cleanup_attempted and proof is None:
            binding.unresolved = True
            return None
        binding.terminal_reply = reply
        binding.unresolved = False
        return reply

    def _remember_completed_task_cleanup(self, binding: _OwnerOperationBinding) -> None:
        """Retain a same-visit witness only after the child and owner pump have returned."""
        if self._generation_source is None or binding.kind != "TASK":
            return
        operation = binding.operation
        evidence = binding.launch_evidence
        lock = binding.profile_lock
        request = binding.resolution_request
        receipt = binding.session_join
        if (
            type(operation) is not TaskOwnerOperation
            or evidence is None
            or lock is None
            or lock.held
            or binding.unresolved
            or not binding.cleanup_attempted
            or not binding.scope_empty_proven
            or binding.terminal_reply is None
            or binding.terminal_reply.resolution != "RESOLVED"
            or request is None
            or receipt is None
            or not external_session_join_receipt_matches(evidence.placement.streams, receipt)
            or binding.manager_anchor is not None
            or binding.manager_anchor_context is not None
            or binding.cleanup_guard is None
            or binding.cleanup_guard._binding is not binding
        ):
            return
        from agent_harness.providers.codex.process_supervisor import ProcessScopeSupervisor

        supervisor = evidence.supervisor
        if (
            type(supervisor) is not ProcessScopeSupervisor
            or not supervisor._process_waited
            or not supervisor._output_endpoints_finalized
            or supervisor._lock is not None
        ):
            return
        try:
            self._generation_source.validate(binding, for_launch=False)
        except Exception:
            return
        self._completed_task_cleanup = binding

    def _claim_completed_task_cleanup(
        self, invocation_key: ProviderInvocationKey
    ) -> _OwnerOperationBinding:
        """Claim the exact cleanup witness once from its original Task visit."""
        binding = self._completed_task_cleanup
        if binding is None:
            raise ProductOwnerOperationError("no completed Task cleanup witness is available")
        operation = binding.operation
        if (
            type(operation) is not TaskOwnerOperation
            or asyncio.current_task() is not binding.owner_task
            or binding.lease._gate._active_lease is not binding.lease
            or binding.lease.generation != binding.generation
            or binding.task_lock is None
        ):
            raise ProductOwnerOperationError("completed Task cleanup witness is stale")
        if type(invocation_key) is not ProviderInvocationKey:
            raise ProductOwnerOperationError("completed Task cleanup invocation differs")
        self._validate_claimed_task_cleanup(binding, invocation_key)
        self._completed_task_cleanup = None
        return binding

    def _validate_claimed_task_cleanup(
        self,
        binding: _OwnerOperationBinding,
        invocation_key: ProviderInvocationKey,
        *,
        active_task_recovery: bool = False,
    ) -> None:
        """Revalidate the exact joined cleanup witness during a same-visit recovery pass."""
        operation = binding.operation
        evidence = binding.launch_evidence
        lock = binding.profile_lock
        if (
            type(operation) is not TaskOwnerOperation
            or self._generation_source is None
            or invocation_key != operation.invocation_key
            or asyncio.current_task() is not binding.owner_task
            or binding.lease._owner_task is not binding.owner_task
            or binding.lease._gate._active_lease is not binding.lease
            or binding.lease.generation != binding.generation
            or binding.task_key.project_id != invocation_key.scope.project_id
            or binding.task_key.task_id != invocation_key.scope.task_id
            or operation.profile_id != binding.pins.profile_id
            or evidence is None
            or lock is None
            or lock.held
            or binding.unresolved
            or not binding.cleanup_attempted
            or not binding.scope_empty_proven
            or binding.terminal_reply is None
            or binding.terminal_reply.resolution != "RESOLVED"
            or binding.resolution_request is None
            or binding.session_join is None
            or not external_session_join_receipt_matches(
                evidence.placement.streams, binding.session_join
            )
            or binding.manager_anchor is not None
            or binding.manager_anchor_context is not None
            or binding.cleanup_guard is None
            or binding.cleanup_guard._binding is not binding
        ):
            raise ProductOwnerOperationError("completed Task cleanup invocation differs")
        from agent_harness.providers.codex.process_supervisor import ProcessScopeSupervisor

        supervisor = evidence.supervisor
        if (
            type(supervisor) is not ProcessScopeSupervisor
            or not supervisor._process_waited
            or not supervisor._output_endpoints_finalized
            or supervisor._lock is not None
        ):
            raise ProductOwnerOperationError("completed Task cleanup has not joined all helpers")
        binding.task_lock.revalidate(binding.task_key)
        try:
            self._generation_source.validate(
                binding,
                for_launch=False,
                active_task_recovery=active_task_recovery,
            )
        except Exception as error:
            raise ProductOwnerOperationError("completed Task cleanup authority changed") from error

    def _register_owner_visit_finalizer(
        self,
        binding: _OwnerOperationBinding,
        key: TaskKey,
        task_lock: Any,
        lease: ProductProcessUseLease,
        finalizer: OwnerVisitFinalizer,
    ) -> None:
        """Retain async cleanup for proof sessions until this exact Task visit ends."""
        if (
            type(binding) is not _OwnerOperationBinding
            or binding.task_key != key
            or binding.task_lock is not task_lock
            or binding.lease is not lease
            or asyncio.current_task() is not binding.owner_task
            or not callable(finalizer)
        ):
            raise ProductOwnerOperationError(
                "recovery finalizer differs from the active Task visit"
            )
        self._owner_visit_finalizers.append((key, task_lock, lease, finalizer))

    async def _finish_owner_visit(
        self, key: TaskKey, task_lock: Any, lease: ProductProcessUseLease
    ) -> None:
        """Invalidate unconsumed proof sessions before the visit releases its Task lock/lease."""
        owner = asyncio.current_task()
        if (
            owner is None
            or lease._owner_task is not owner
            or lease._gate._active_lease is not lease
        ):
            raise ProductOwnerOperationError("owner visit finalizer has no active exact lease")
        if any(
            finalizer_key != key or finalizer_lock is not task_lock or finalizer_lease is not lease
            for finalizer_key, finalizer_lock, finalizer_lease, _finalizer in (
                self._owner_visit_finalizers
            )
        ):
            raise ProductOwnerOperationError("owner visit finalizer differs from its Task lock")
        finalizers = tuple(reversed(self._owner_visit_finalizers))
        self._owner_visit_finalizers.clear()
        try:
            first_error: BaseException | None = None
            for _key, _task_lock, _lease, finalizer in finalizers:
                try:
                    await finalizer()
                except BaseException as error:
                    if first_error is None:
                        first_error = error
            if first_error is not None:
                raise first_error
        finally:
            self._completed_task_cleanup = None

    async def stop_active_exact_unit(self) -> object:
        """Acquire a live pinned anchor and stop only the exact retained operation unit."""
        from agent_harness.providers.codex.unit_stopper import (
            UnitStopResult,
            _request_stop_active_exact_unit,
        )

        binding = self._active_binding
        if binding is None:
            raise ProductOwnerOperationError("there is no active owner operation")
        if isinstance(binding.stop_result, UnitStopResult):
            self._require_owner_binding(binding)
            if self._generation_source is None:
                raise ProductOwnerOperationError("generation-owned phase source is unavailable")
            request = binding.resolution_request
            receipt = binding.session_join
            if (
                request is None
                or receipt is None
                or binding.placement is None
                or request.request_id != binding.placement.request_id
                or request.result_id != binding.placement.result_id
                or not external_session_join_receipt_matches(binding.placement.streams, receipt)
                or binding.manager_anchor is None
            ):
                raise ProductOwnerOperationError("retained exact-stop evidence is incomplete")
            self._generation_source.validate(binding, for_launch=False)
            await binding.manager_anchor.revalidate()
            self._require_owner_binding(binding)
            if binding.launch_request is None or binding.profile_lock is None:
                raise ProductOwnerOperationError("retained exact-stop pins are unavailable")
            self._validate_launch(binding, binding.launch_request, binding.profile_lock)
            evidence = binding.launch_evidence
            if evidence is None:
                raise ProductOwnerOperationError("retained exact-stop evidence is unavailable")
            evidence.validate_for(binding.pins, binding.operation)
            self._generation_source.validate(binding, for_launch=False)
            return binding.stop_result
        guard = self._issue_active_cleanup_guard()
        evidence = guard._evidence()
        parent = evidence.process_use_record.intent
        context = (
            pinned_manager_anchor(evidence.typed_intent, parent, guard._binding.pins.capsule)
            if self._fake_composition is None
            else self._fake_composition.open_manager_anchor(
                evidence.typed_intent, parent, guard._binding.pins.capsule
            )
        )
        try:
            anchor = await context.__aenter__()
            binding.manager_anchor_context = context
            binding.manager_anchor = anchor
            result = await _request_stop_active_exact_unit(
                guard,
                anchor,
                _unit_observer=(
                    observe_exact_unit
                    if self._fake_composition is None
                    else self._fake_composition.observe_exact_unit
                ),
            )
        except BaseException:
            binding.unresolved = True
            raise
        binding.cleanup_attempted = True
        binding.unresolved = True
        binding.stop_result = result
        return result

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
        if operation.task_key != key:
            raise ProductOwnerOperationError("operation Task differs from the held Task lock")
        if type(operation) is not (TaskOwnerOperation if kind == "TASK" else QuotaOwnerOperation):
            raise ProductOwnerOperationError("operation kind does not match its binding")
        pins = self._resolve_pins(key.project_id, operation.profile_id)
        if pins.execution_basis not in (
            "CODEX_PROCESS_BOUND_V1",
            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
        ):
            raise ProductOwnerOperationError("fixed-fake owners cannot request Codex process use")
        if read_current_process_identity() != pins.owner_process:
            raise ProductOwnerOperationError("owner process identity changed")
        task_lock.revalidate(key)
        binding = _OwnerOperationBinding(
            owner_task=owner,
            task_key=key.model_copy(deep=True),
            task_lock=task_lock,
            lease=lease,
            generation=self._generation,
            pins=pins,
            kind=kind,
            operation=operation,
        )
        self._completed_task_cleanup = None
        if self._generation_source is not None:
            try:
                self._generation_source.validate(binding, for_launch=True)
            except Exception as error:
                raise ProductOwnerOperationError(
                    "generation does not admit this operation"
                ) from error
        self._active_binding = binding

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
                    if self._generation_source is not None:
                        try:
                            self._generation_source.validate(binding, for_launch=True)
                        except Exception as error:
                            raise ProductProcessUseRequestRejected(
                                "generation phase does not admit process use"
                            ) from error
                    try:
                        self._validate_launch(binding, request, lock_source)
                    except ProductOwnerOperationError as error:
                        raise ProductProcessUseRequestRejected(str(error)) from error
                    try:
                        # Same per-use gate as the adapter and quota paths, rechecked under the
                        # held profile lock before the owner spawns; a refusal is a clean
                        # pre-launch rejection.
                        require_eligible_credential(
                            Path(binding.pins.capsule.profiles_root.path),
                            request.profile_id,
                            operation="TASK" if binding.kind == "TASK" else "QUOTA",
                        )
                    except CredentialNotEligibleError as error:
                        raise ProductProcessUseRequestRejected(
                            f"credential is not eligible ({error.code})"
                        ) from None
                    binding.launch_request = request
                    binding.profile_lock = lock_source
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
                    binding.launch_evidence = evidence
                    if self._generation_source is not None:
                        self._generation_source.validate(binding, for_launch=True)
            except ProductProcessUseRequestRejected as error:
                if not handler_entered and type(error) is ProductProcessUseRequestRejected:
                    raise
                if handler_entered:
                    binding.unresolved = True
                    raise ProductProcessUsePumpUnresolved(
                        "owner launch handler failed after entry; outcome is unresolved"
                    ) from error
                raise ProductProcessUseRequestRejected(
                    "launch admission or preflight was refused"
                ) from error
            except ProductProcessUseRequestCancelled as error:
                if not handler_entered and type(error) is ProductProcessUseRequestCancelled:
                    raise
                if handler_entered:
                    binding.unresolved = True
                    raise ProductProcessUsePumpUnresolved(
                        "owner launch handler cancelled after entry; outcome is unresolved"
                    ) from error
                raise ProductProcessUseRequestCancelled from error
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
            binding.resolution_request = request
            try:
                reply = await self._resolution_handler(request, receipt)
            except BaseException:
                binding.unresolved = True
                raise
            if reply is None and self._generation_source is None:
                binding.unresolved = True
                return None
            if reply is not None and (
                type(reply) is not ProcessUseTerminalReply
                or reply.request_id != placement.request_id
                or reply.result_id != placement.result_id
            ):
                binding.unresolved = True
                raise ProductOwnerOperationError("terminal reply differs from retained placement")
            if self._generation_source is None:
                assert reply is not None
                return self._deliver_terminal_reply(binding, reply)
            try:
                proof = await self._settle_and_prove_scope_empty(binding, request, receipt)
            except BaseException:
                binding.unresolved = True
                raise
            owner_reply = ProcessUseTerminalReply(
                request_id=placement.request_id,
                result_id=placement.result_id,
                resolution="RESOLVED",
            )
            return self._deliver_terminal_reply(binding, owner_reply, proof=proof)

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

        try:
            result = await pump.run_with_port(with_channel)
            self._remember_completed_task_cleanup(binding)
            return result
        finally:
            if not binding.unresolved and self._active_binding is binding:
                self._active_binding = None

    def _resolve_pins(self, project_id: str, profile_id: str) -> ProductOwnerOperationPins:
        pins = self._pins
        if isinstance(pins, ProductOwnerOperationPinSet):
            selected = pins.resolve(project_id, profile_id)
        else:
            if pins.profile_id != profile_id:
                raise ProductOwnerOperationError("operation profile differs from owner pins")
            if (project_id, profile_id) not in pins.capsule.project_profiles:
                raise ProductOwnerOperationError(
                    "operation Project/profile is absent from owner pins"
                )
            selected = pins
        return selected

    async def _settle_and_prove_scope_empty(
        self,
        binding: _OwnerOperationBinding,
        request: ProcessUseResolutionRequest,
        receipt: ExternalAppServerJoinReceipt,
    ) -> object:
        """Settle parent work, prove the exact bound subtree empty, then close descriptors."""
        self._require_owner_binding(binding)
        evidence = binding.launch_evidence
        placement = binding.placement
        if (
            evidence is None
            or placement is None
            or placement.streams is not evidence.placement.streams
        ):
            raise ProductOwnerOperationError("scope proof lost the retained launch evidence")
        if (
            binding.resolution_request != request
            or binding.session_join is not receipt
            or not external_session_join_receipt_matches(placement.streams, receipt)
        ):
            raise ProductOwnerOperationError("scope proof requires the exact joined resolution")
        supervisor = evidence.supervisor
        from agent_harness.providers.codex.process_supervisor import (
            LifecycleResult,
            Resolution,
            ScopeResolutionRequest,
            _issue_scope_proof_release_ticket,
        )

        scope_request = ScopeResolutionRequest(
            request_id=request.request_id,
            result_id=request.result_id,
            resolution=request.resolution,
        )
        settle = supervisor.finish if request.resolution == "FINISH" else supervisor.abort
        settled = await settle(scope_request, session_join=receipt)
        self._require_owner_binding(binding)
        if type(settled) is not LifecycleResult:
            raise ProductOwnerOperationError("scope supervisor did not return a settled result")
        if settled.resolution is not Resolution.UNRESOLVED or settled.reason not in {
            "accepted exact-unit cleanup and fresh emptiness evidence are unavailable",
            "process exit was not observed before the bound",
        }:
            raise ProductOwnerOperationError("scope supervisor uncertainty is not recoverable here")
        from agent_harness.providers.codex.process_supervisor import ProcessScopeSupervisor

        if type(supervisor) is not ProcessScopeSupervisor:
            raise ProductOwnerOperationError("scope cleanup requires its retained supervisor")
        stop_result = await self.stop_active_exact_unit()
        self._require_owner_binding(binding)
        if getattr(stop_result, "status", None) not in (
            "NO_STOP",
            "COMMAND_COMPLETED",
            "COMMAND_UNCERTAIN",
        ):
            raise ProductOwnerOperationError("exact-unit stop did not settle")
        if not await supervisor.wait_for_process_exit():
            raise ProductOwnerOperationError("retained subprocess did not exit after exact stop")
        self._require_owner_binding(binding)
        await self._prove_empty_subtree(binding)

        anchor = binding.manager_anchor
        anchor_context = binding.manager_anchor_context
        lock_source = binding.profile_lock
        if anchor is None or anchor_context is None or lock_source is None:
            raise ProductOwnerOperationError("scope proof lost a parent-owned descriptor")
        task_lock = binding.task_lock
        source = self._generation_source
        if source is None:
            raise ProductOwnerOperationError("generation source is unavailable after proof")
        task_lock.revalidate(binding.task_key)
        source.validate(binding, for_launch=False)
        proof = _VerifiedOwnerScopeEmpty()
        _VERIFIED_OWNER_SCOPE_EMPTY[proof] = (binding, request, receipt)
        try:
            ticket = _issue_scope_proof_release_ticket(supervisor, scope_request, receipt, proof)
            if not await supervisor.close_output_endpoints_after_proven_empty(ticket):
                raise ProductOwnerOperationError(
                    "retained subprocess output endpoints did not finalize"
                )
            await self._validate_cleanup_after_await(binding, anchor)
            supervisor.release_after_proven_empty(ticket)
            anchor.close_after_revalidation()
            await anchor_context.__aexit__(None, None, None)
            binding.manager_anchor = None
            binding.manager_anchor_context = None
        except BaseException:
            _VERIFIED_OWNER_SCOPE_EMPTY.pop(proof, None)
            binding.scope_empty_proven = False
            raise
        return proof

    async def _prove_empty_subtree(self, binding: _OwnerOperationBinding) -> None:
        """Validate two exact terminal observations around one complete cgroup snapshot."""
        evidence = binding.launch_evidence
        anchor = binding.manager_anchor
        if evidence is None or anchor is None:
            raise ProductOwnerOperationError("scope proof has no retained evidence or anchor")
        self._require_owner_binding(binding)
        intent = evidence.typed_intent
        parent = evidence.process_use_record.intent
        capsule = binding.pins.capsule
        source = self._generation_source
        if source is None:
            raise ProductOwnerOperationError("generation source is unavailable for active proof")
        if type(intent) not in (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2):
            raise ProductOwnerOperationError("scope proof requires an exact V2 intent")
        source.validate(binding, for_launch=False)
        manager_before = await anchor.revalidate()
        await self._validate_cleanup_after_await(binding, anchor)
        observe_unit = (
            observe_exact_unit
            if self._fake_composition is None
            else self._fake_composition.observe_exact_unit
        )
        before = await observe_unit(intent, parent, capsule, anchor)
        await self._validate_cleanup_after_await(binding, anchor)
        snapshot = (
            observe_cgroup_v2_subtree_snapshot(intent, parent, capsule)
            if self._fake_composition is None
            else self._fake_composition.observe_subtree(intent, parent, capsule)
        )
        self._validate_unit_and_snapshot(binding, before, snapshot)
        self._require_owner_binding(binding)
        source.validate(binding, for_launch=False)
        after = await observe_unit(intent, parent, capsule, anchor)
        await self._validate_cleanup_after_await(binding, anchor)
        manager_after = await anchor.revalidate()
        await self._validate_cleanup_after_await(binding, anchor)
        self._validate_unit_and_snapshot(binding, after, snapshot)
        if (
            before.observed_at > snapshot.started_at
            or snapshot.started_at > snapshot.completed_at
            or snapshot.completed_at > after.observed_at
        ):
            raise ProductOwnerOperationError(
                "exact observations do not bracket the cgroup snapshot"
            )
        if not same_retained_manager_identity(manager_before, manager_after):
            raise ProductOwnerOperationError("manager identity changed during empty-scope proof")
        if isinstance(before, UnitAbsentObservation) and not isinstance(
            after, UnitAbsentObservation
        ):
            raise ProductOwnerOperationError("exact unit appeared during empty-scope proof")
        if isinstance(before, UnitPresentStoppedPrunedObservation) and isinstance(
            after, UnitPresentStoppedObservation
        ):
            raise ProductOwnerOperationError("pruned exact unit reappeared during proof")
        if (
            isinstance(before, UnitPresentStoppedPrunedObservation)
            or isinstance(after, UnitPresentStoppedPrunedObservation)
        ) and snapshot.observation.status != "ABSENT":
            raise ProductOwnerOperationError("pruned unit requires an independently absent subtree")
        binding.scope_empty_proven = True

    async def _validate_cleanup_after_await(
        self,
        binding: _OwnerOperationBinding,
        anchor: PinnedManagerAnchor,
    ) -> None:
        self._require_owner_binding(binding)
        await anchor.revalidate()
        self._require_owner_binding(binding)
        source = self._generation_source
        if source is None:
            raise ProductOwnerOperationError("generation source is unavailable during cleanup")
        source.validate(binding, for_launch=False)
        evidence = binding.launch_evidence
        request = binding.launch_request
        lock_source = binding.profile_lock
        if evidence is None or request is None or lock_source is None:
            raise ProductOwnerOperationError("cleanup lost retained owner pins")
        self._validate_launch(binding, request, lock_source)
        evidence.validate_for(binding.pins, binding.operation)

    @staticmethod
    def _validate_unit_and_snapshot(
        binding: _OwnerOperationBinding,
        unit: object,
        snapshot: object,
    ) -> None:
        evidence = binding.launch_evidence
        if evidence is None:
            raise ProductOwnerOperationError("scope proof lost its launch evidence")
        intent = evidence.typed_intent
        observed = evidence.observed
        if type(unit) is UnitPresentActiveObservation:
            raise ProductOwnerOperationError("active unit cannot prove an empty scope")
        if type(unit) not in (
            UnitAbsentObservation,
            UnitPresentStoppedObservation,
            UnitPresentStoppedPrunedObservation,
        ):
            raise ProductOwnerOperationError("exact-unit observation is unresolved or mismatched")
        checked_unit = cast(UnitObservation, unit)
        if checked_unit.unit_name != intent.unit_name:
            raise ProductOwnerOperationError("exact-unit observation is unresolved or mismatched")
        if type(checked_unit) is not UnitAbsentObservation:
            present_unit = cast(
                UnitPresentStoppedObservation | UnitPresentStoppedPrunedObservation,
                checked_unit,
            )
            if (
                present_unit.unit_id != intent.unit_name
                or present_unit.description
                != expected_unit_description(
                    intent.process_use_id, intent.launch_token, intent.capsule_digest
                )
                or present_unit.slice != intent.unit_slice
                or present_unit.invocation_id != observed.invocation_id
                or (
                    type(present_unit) is UnitPresentStoppedObservation
                    and present_unit.control_group != observed.control_group
                )
            ):
                raise ProductOwnerOperationError(
                    "terminal unit differs from retained OBSERVED identity"
                )
        if type(snapshot) is not CgroupV2SubtreeSnapshot:
            raise ProductOwnerOperationError("cgroup snapshot is incomplete or untyped")
        if type(snapshot.observation) not in (CgroupSubtreeAbsent, CgroupSubtreePopulatedEmpty):
            raise ProductOwnerOperationError("cgroup snapshot is not a complete empty result")
        if (
            snapshot.observation.control_group != intent.expected_control_group
            or snapshot.cgroup2_mount_point_identity != binding.pins.capsule.cgroup_root
            or snapshot.observation.status not in ("ABSENT", "POPULATED")
            or (
                snapshot.observation.status == "POPULATED"
                and getattr(snapshot.observation, "populated", None) != 0
            )
        ):
            raise ProductOwnerOperationError("exact cgroup subtree is not proven empty")

    def _require_owner_binding(self, binding: _OwnerOperationBinding) -> None:
        if asyncio.current_task() is not binding.owner_task:
            raise ProductOwnerOperationError("only the owning Product task may route requests")
        if self._active_binding is not binding:
            raise ProductOwnerOperationError("owner operation binding is no longer active")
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
    "ProductOwnerOperationPinSet",
    "ProductOwnerOperationPins",
    "QuotaOwnerOperation",
    "TaskOwnerOperation",
]
