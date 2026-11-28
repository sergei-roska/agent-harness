"""Offline-composable recovery coordinator for Codex V2 profile process uses."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from agent_harness.providers.codex.cgroup_v2 import (
    CgroupV2ProfileScopeInventory,
    CgroupV2SubtreeSnapshot,
    observe_cgroup_v2_profile_scope_inventory,
    observe_cgroup_v2_subtree_snapshot,
)
from agent_harness.providers.codex.manager_context import (
    ManagerAnchorSnapshot,
    PinnedManagerAnchor,
    pinned_manager_anchor,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_use import (
    CodexObservedProcessUseV2,
    CodexProcessUseIntentV2,
    CodexProvenEmptyEvidence,
    CodexProvenEmptyProcessUseV2,
    QuotaObservationProcessUseIntentV2,
    TaskAttemptProcessUseIntentV2,
    UnitAbsentObservation,
    UnitObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
    decode_observed_process_use_v2,
    decode_process_use_intent_v2,
    decode_proven_empty_process_use,
    proven_empty_event_input,
    validate_proven_empty_process_use,
)
from agent_harness.providers.codex.profile_recovery_lock import (
    HeldProfileRecoveryLock,
    acquire_profile_recovery_lock,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.unit_observer import observe_exact_unit
from agent_harness.providers.codex.unit_stopper import (
    RecoveryStopGuard,
    UnitStopResult,
    request_stop_exact_unit,
)
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderInvocationKey,
    ProviderProcessUseCursor,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUseRecord,
)


class ProcessUseRecoveryError(RuntimeError):
    """One profile's process-use set could not be safely recovered."""


class RecoveryOwnerFence(Protocol):
    """Caller-owned Runtime generation fence held for the entire recovery operation."""

    async def __aenter__(self) -> None: ...

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...


@dataclass(frozen=True)
class ProcessUseRecoveryResult:
    """Journal events appended in this pass and already completed records in the profile."""

    events: tuple[ProviderProcessUseEvent, ...]
    recovered_process_use_ids: tuple[str, ...]
    already_proven_empty_ids: tuple[str, ...]
    profile_inventory: CgroupV2ProfileScopeInventory


@dataclass(frozen=True)
class ProcessUseRecoverySession:
    """Exact recovery result and lock capability retained until context exit."""

    result: ProcessUseRecoveryResult
    profile_lock: HeldProfileRecoveryLock
    journal_records: tuple[ProviderProcessUseRecord, ...]


@dataclass(frozen=True)
class _ValidatedRecord:
    record: ProviderProcessUseRecord
    parent: ProviderProcessUseIntent
    intent: CodexProcessUseIntentV2
    previous_observed: CodexObservedProcessUseV2 | None
    previous_proven_empty: CodexProvenEmptyEvidence | None
    terminal: bool


@dataclass(frozen=True)
class ValidatedProcessUseRecord:
    """Public validated facts for one complete process-use record history."""

    intent: CodexProcessUseIntentV2
    terminal: bool


_ManagerFactory = Callable[..., AbstractAsyncContextManager[PinnedManagerAnchor]]
_UnitObserver = Callable[..., Awaitable[UnitObservation]]
_SubtreeObserver = Callable[..., CgroupV2SubtreeSnapshot]
_InventoryObserver = Callable[..., CgroupV2ProfileScopeInventory]
_LockAcquirer = Callable[[RecoveryCapsuleV2, str], HeldProfileRecoveryLock]
_Stopper = Callable[..., Awaitable[UnitStopResult]]
_LockedResultConsumer = Callable[
    [ProcessUseRecoveryResult, HeldProfileRecoveryLock], Awaitable[bool]
]


def _validate_record(
    record: ProviderProcessUseRecord,
    capsule: RecoveryCapsuleV2,
    runtime_id: str,
    owner_generation: int,
    profile_id: str,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> _ValidatedRecord:
    parent = record.intent
    if (
        record.intent_digest != hashlib.sha256(parent.intent_payload).hexdigest()
        or parent.runtime_id != runtime_id
        or parent.owner_generation != owner_generation
        or parent.capsule_digest != capsule_sha256(capsule)
        or parent.provider_id != "provider.codex"
        or parent.profile_id != profile_id
    ):
        raise ProcessUseRecoveryError("retained process-use identity is inconsistent")
    try:
        intent = decode_process_use_intent_v2(parent.intent_payload, parent, capsule)
        if type(intent) not in (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2):
            raise ValueError("process-use purpose is unsupported")
        previous_recorded_at = parent.intent_at
        previous_observed: CodexObservedProcessUseV2 | None = None
        previous_proven_empty: CodexProvenEmptyEvidence | None = None
        terminal = False
        for sequence, event in enumerate(record.events, start=1):
            if terminal:
                raise ValueError("process-use history contains an event after terminal proof")
            if (
                event.process_use_id != parent.process_use_id
                or event.sequence != sequence
                or event.recorded_at < previous_recorded_at
                or event.event_digest != hashlib.sha256(event.event_payload).hexdigest()
            ):
                raise ValueError("process-use event sequence or digest is invalid")
            if event.event_kind == "OBSERVED" and sequence == 1:
                previous_observed = decode_observed_process_use_v2(
                    event.event_payload, parent, intent, capsule
                )
            elif event.event_kind == "PROVEN_EMPTY":
                if sequence == 2 and previous_observed is None:
                    raise ValueError("OBSERVED-to-PROVEN_EMPTY transition has no OBSERVED event")
                evidence = decode_proven_empty_process_use(
                    event.event_payload,
                    parent,
                    intent,
                    capsule,
                    previous_observed,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
                if event.recorded_at < max(
                    evidence.unit_observation_after.observed_at,
                    evidence.filesystem_check_completed_at,
                ):
                    raise ValueError("PROVEN_EMPTY event predates its source evidence")
                terminal = True
                previous_proven_empty = evidence
            else:
                raise ValueError("process-use history contains an unsupported transition")
            previous_recorded_at = event.recorded_at
        return _ValidatedRecord(
            record, parent, intent, previous_observed, previous_proven_empty, terminal
        )
    except (TypeError, ValueError) as error:
        if isinstance(error, ProcessUseRecoveryError):
            raise
        raise ProcessUseRecoveryError("process-use history is invalid") from error


def validate_process_use_record(
    record: ProviderProcessUseRecord,
    capsule: RecoveryCapsuleV2,
    runtime_id: str,
    owner_generation: int,
    profile_id: str,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> ValidatedProcessUseRecord:
    """Validate a complete retained record history and return its exact typed V2 intent."""
    if type(capsule) is not RecoveryCapsuleV2:
        raise TypeError("process-use record validation requires RecoveryCapsuleV2")
    validated = _validate_record(
        record,
        capsule,
        runtime_id,
        owner_generation,
        profile_id,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    )
    return ValidatedProcessUseRecord(intent=validated.intent, terminal=validated.terminal)


def _read_profile_records(
    journal: ProcessUseJournalStore,
    capsule: RecoveryCapsuleV2,
    runtime_id: str,
    owner_generation: int,
    profile_id: str,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> tuple[_ValidatedRecord, ...]:
    cursor: ProviderProcessUseCursor | None = None
    watermark: int | None = None
    seen_ids: set[str] = set()
    selected: list[_ValidatedRecord] = []
    while True:
        page = journal.list_process_uses(runtime_id, owner_generation, limit=64, cursor=cursor)
        for record in page.records:
            parent = record.intent
            if parent.runtime_id != runtime_id or parent.owner_generation != owner_generation:
                raise ProcessUseRecoveryError("process-use page crossed its generation boundary")
            if parent.process_use_id in seen_ids:
                raise ProcessUseRecoveryError("process-use pagination repeated an identity")
            seen_ids.add(parent.process_use_id)
            if parent.profile_id == profile_id:
                selected.append(
                    _validate_record(
                        record,
                        capsule,
                        runtime_id,
                        owner_generation,
                        profile_id,
                        stored_boot_id=stored_boot_id,
                        current_boot_id=current_boot_id,
                    )
                )
        next_cursor = page.next_cursor
        if next_cursor is None:
            break
        if (
            next_cursor.runtime_id != runtime_id
            or next_cursor.owner_generation != owner_generation
            or (
                cursor is not None
                and next_cursor.after_process_use_id <= cursor.after_process_use_id
            )
            or (watermark is not None and next_cursor.snapshot_rowid != watermark)
        ):
            raise ProcessUseRecoveryError("process-use pagination cursor is inconsistent")
        watermark = next_cursor.snapshot_rowid
        cursor = next_cursor
    if not selected:
        raise ProcessUseRecoveryError("profile has no retained process-use records")
    roots = {
        (item.intent.manager_control_group_root, item.intent.manager_control_group_root_identity)
        for item in selected
    }
    if len(roots) != 1:
        raise ProcessUseRecoveryError("profile process-use records have mismatched manager roots")
    return tuple(selected)


def _read_generation_records(
    journal: ProcessUseJournalStore,
    capsule: RecoveryCapsuleV2,
    runtime_id: str,
    owner_generation: int,
    *,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> tuple[_ValidatedRecord, ...]:
    cursor: ProviderProcessUseCursor | None = None
    watermark: int | None = None
    seen_ids: set[str] = set()
    selected: list[_ValidatedRecord] = []
    while True:
        page = journal.list_process_uses(runtime_id, owner_generation, limit=64, cursor=cursor)
        for record in page.records:
            parent = record.intent
            if parent.runtime_id != runtime_id or parent.owner_generation != owner_generation:
                raise ProcessUseRecoveryError("process-use page crossed its generation boundary")
            if parent.process_use_id in seen_ids:
                raise ProcessUseRecoveryError("process-use pagination repeated an identity")
            seen_ids.add(parent.process_use_id)
            if parent.profile_id not in {item.profile_id for item in capsule.profiles}:
                raise ProcessUseRecoveryError("process-use profile is absent from the capsule")
            selected.append(
                _validate_record(
                    record,
                    capsule,
                    runtime_id,
                    owner_generation,
                    parent.profile_id,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
            )
        next_cursor = page.next_cursor
        if next_cursor is None:
            break
        if (
            next_cursor.runtime_id != runtime_id
            or next_cursor.owner_generation != owner_generation
            or (
                cursor is not None
                and next_cursor.after_process_use_id <= cursor.after_process_use_id
            )
            or (watermark is not None and next_cursor.snapshot_rowid != watermark)
        ):
            raise ProcessUseRecoveryError("process-use pagination cursor is inconsistent")
        watermark = next_cursor.snapshot_rowid
        cursor = next_cursor
    roots_by_profile: dict[str, set[tuple[object, object]]] = {}
    for item in selected:
        roots_by_profile.setdefault(item.intent.profile_id, set()).add(
            (
                item.intent.manager_control_group_root,
                item.intent.manager_control_group_root_identity,
            )
        )
    if any(len(roots) != 1 for roots in roots_by_profile.values()):
        raise ProcessUseRecoveryError("profile process-use records have mismatched manager roots")
    return tuple(selected)


def _check_unit_observation(
    observation: UnitObservation,
    intent: CodexProcessUseIntentV2,
) -> None:
    if (
        not isinstance(
            observation,
            (
                UnitAbsentObservation,
                UnitPresentStoppedObservation,
                UnitPresentStoppedPrunedObservation,
            ),
        )
        or observation.unit_name != intent.unit_name
    ):
        raise ProcessUseRecoveryError("exact unit is active, mismatched, or unresolved")


def _check_empty_snapshot(
    snapshot: CgroupV2SubtreeSnapshot,
    intent: CodexProcessUseIntentV2,
    capsule: RecoveryCapsuleV2,
) -> None:
    observation = snapshot.observation
    if (
        observation.control_group != intent.expected_control_group
        or observation.status not in {"ABSENT", "POPULATED"}
        or (observation.status == "POPULATED" and getattr(observation, "populated", None) != 0)
        or snapshot.cgroup2_mount_point_identity != capsule.cgroup_root
    ):
        raise ProcessUseRecoveryError("exact cgroup subtree is not completely empty")


def _same_manager(before: ManagerAnchorSnapshot, after: ManagerAnchorSnapshot) -> bool:
    return same_retained_manager_identity(before, after)


def _check_observation_bracket(
    before: UnitObservation,
    filesystem: CgroupV2SubtreeSnapshot,
    after: UnitObservation,
) -> None:
    if (
        before.observed_at > filesystem.started_at
        or filesystem.started_at > filesystem.completed_at
        or filesystem.completed_at > after.observed_at
    ):
        raise ProcessUseRecoveryError("unit observations do not bracket the cgroup snapshot")


def _build_evidence(
    *,
    item: _ValidatedRecord,
    capsule: RecoveryCapsuleV2,
    manager_before: ManagerAnchorSnapshot,
    manager_after: ManagerAnchorSnapshot,
    unit_before: UnitObservation,
    filesystem: CgroupV2SubtreeSnapshot,
    unit_after: UnitObservation,
) -> CodexProvenEmptyProcessUseV2:
    parent = item.parent
    intent = item.intent
    service_name = f"user@{capsule.runtime_uid}.service"
    return CodexProvenEmptyProcessUseV2.model_validate(
        {
            "process_use_id": parent.process_use_id,
            "runtime_id": parent.runtime_id,
            "owner_generation": parent.owner_generation,
            "capsule_digest": parent.capsule_digest,
            "provider_id": parent.provider_id,
            "profile_id": parent.profile_id,
            "unit_name": parent.unit_name,
            "manager_namespace": intent.manager_namespace,
            "intent_payload_version": intent.payload_version,
            "resolver_version": intent.resolver_version,
            "unit_slice": intent.unit_slice,
            "manager_control_group_root": intent.manager_control_group_root,
            "manager_control_group_root_identity_before": (
                manager_before.manager_control_group_root_identity
            ),
            "manager_control_group_root_identity_after": (
                manager_after.manager_control_group_root_identity
            ),
            "unit_component": intent.unit_component,
            "expected_control_group": intent.expected_control_group,
            "transition": (
                "OBSERVED_TO_PROVEN_EMPTY"
                if item.previous_observed is not None
                else "INTENT_TO_PROVEN_EMPTY"
            ),
            "manager_endpoint": "local-system-manager",
            "manager_user_unit_name": service_name,
            "user_service_unit_name": manager_before.user_service_unit_name,
            "manager_control_group": manager_before.manager_control_group,
            "user_service_control_group": manager_before.user_service_control_group,
            "user_service_main_pid": manager_before.user_service_main_pid,
            "main_pid_before": manager_before.user_service_main_pid,
            "main_pid_after": manager_after.user_service_main_pid,
            "main_pid_start_time_before": manager_before.main_pid_start_time,
            "main_pid_start_time_after": manager_after.main_pid_start_time,
            "proc_main_pid_cgroup": manager_before.proc_main_pid_cgroup,
            "attestation_version": 1,
            "observer_cgroup_namespace": manager_before.observer_cgroup_namespace,
            "observer_mount_namespace": manager_before.observer_mount_namespace,
            "user_manager_init_scope_control_group": (
                manager_before.user_manager_init_scope_control_group
            ),
            "mount_id_set_sha256": manager_before.mount_id_set_sha256,
            "mount_count": manager_before.mount_count,
            "mountinfo_attempts": manager_before.mountinfo_attempts,
            "attested_cgroup2_mount_id": manager_before.cgroup2_mount_id,
            "manager_peer_binding": "NONE",
            "cgroup2_filesystem": "cgroup2",
            "cgroup2_mount_root": "/",
            "cgroup2_mount_id": filesystem.cgroup2_mount_id,
            "cgroup2_mount_point_identity": filesystem.cgroup2_mount_point_identity,
            "pinned_cgroup_root_identity": capsule.cgroup_root,
            "unit_observation_before": unit_before,
            "filesystem_check_started_at": filesystem.started_at,
            "filesystem_check_completed_at": filesystem.completed_at,
            "subtree_result": filesystem.observation,
            "unit_observation_after": unit_after,
            "previous_observed_invocation_id": (
                item.previous_observed.invocation_id if item.previous_observed is not None else None
            ),
            "previous_observed_control_group": (
                item.previous_observed.control_group if item.previous_observed is not None else None
            ),
        }
    )


def _validate_direct_terminal_identity(
    evidence: CodexProvenEmptyEvidence,
    previous: CodexProvenEmptyEvidence,
) -> None:
    previous_unit = previous.unit_observation_after
    fresh_units = (evidence.unit_observation_before, evidence.unit_observation_after)

    def same_present_identity(left: UnitObservation, right: UnitObservation) -> bool:
        return (
            isinstance(left, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation))
            and isinstance(
                right, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)
            )
            and left.unit_id == right.unit_id
            and left.unit_name == right.unit_name
            and left.description == right.description
            and left.slice == right.slice
            and left.invocation_id == right.invocation_id
        )

    for fresh_unit in fresh_units:
        if isinstance(previous_unit, UnitAbsentObservation):
            if not isinstance(fresh_unit, UnitAbsentObservation):
                raise ValueError("exact unit appeared after retained ABSENT proof")
        elif isinstance(previous_unit, UnitPresentStoppedPrunedObservation):
            if isinstance(fresh_unit, UnitAbsentObservation):
                previous_unit = fresh_unit
            elif isinstance(
                fresh_unit, UnitPresentStoppedPrunedObservation
            ) and same_present_identity(previous_unit, fresh_unit):
                previous_unit = fresh_unit
            else:
                raise ValueError("pruned exact unit differs from retained PROVEN_EMPTY identity")
        elif isinstance(previous_unit, UnitPresentStoppedObservation):
            if isinstance(fresh_unit, UnitAbsentObservation):
                previous_unit = fresh_unit
            elif (
                isinstance(fresh_unit, UnitPresentStoppedObservation)
                and same_present_identity(previous_unit, fresh_unit)
                and previous_unit.control_group == fresh_unit.control_group
            ):
                previous_unit = fresh_unit
            elif isinstance(
                fresh_unit, UnitPresentStoppedPrunedObservation
            ) and same_present_identity(previous_unit, fresh_unit):
                previous_unit = fresh_unit
            else:
                raise ValueError("exact unit differs from retained PROVEN_EMPTY identity")


async def recover_profile_process_uses(
    runtime_id: str,
    owner_generation: int,
    profile_id: str,
    capsule: RecoveryCapsuleV2,
    journal: ProcessUseJournalStore,
    *,
    recovery_fence: AbstractAsyncContextManager[None],
    stop_guard: RecoveryStopGuard,
    _manager_factory: Callable[..., AbstractAsyncContextManager[PinnedManagerAnchor]] = (
        pinned_manager_anchor
    ),
    _lock_acquirer: Callable[..., HeldProfileRecoveryLock] = acquire_profile_recovery_lock,
    _stopper: Callable[..., Awaitable[UnitStopResult]] = request_stop_exact_unit,
    _unit_observer: Callable[..., Awaitable[UnitObservation]] = observe_exact_unit,
    _subtree_observer: Callable[..., CgroupV2SubtreeSnapshot] = (
        observe_cgroup_v2_subtree_snapshot
    ),
    _inventory_observer: Callable[..., CgroupV2ProfileScopeInventory] = (
        observe_cgroup_v2_profile_scope_inventory
    ),
    _clock: Callable[[], datetime] | None = None,
    target_invocation_key: ProviderInvocationKey | None = None,
    _locked_result_consumer: _LockedResultConsumer | None = None,
    _authority_check: Callable[[], None] | None = None,
    _offline_composition: object | None = None,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> ProcessUseRecoveryResult:
    """Run recovery and release its profile lock before returning, for compatibility."""
    async with recover_profile_process_use_session(
        runtime_id,
        owner_generation,
        profile_id,
        capsule,
        journal,
        recovery_fence=recovery_fence,
        stop_guard=stop_guard,
        _manager_factory=_manager_factory,
        _lock_acquirer=_lock_acquirer,
        _stopper=_stopper,
        _unit_observer=_unit_observer,
        _subtree_observer=_subtree_observer,
        _inventory_observer=_inventory_observer,
        _clock=_clock,
        target_invocation_key=target_invocation_key,
        _locked_result_consumer=_locked_result_consumer,
        _authority_check=_authority_check,
        _offline_composition=_offline_composition,
        stored_boot_id=stored_boot_id,
        current_boot_id=current_boot_id,
    ) as session:
        return session.result


@asynccontextmanager
async def recover_profile_process_use_session(
    runtime_id: str,
    owner_generation: int,
    profile_id: str,
    capsule: RecoveryCapsuleV2,
    journal: ProcessUseJournalStore,
    *,
    recovery_fence: AbstractAsyncContextManager[None],
    stop_guard: RecoveryStopGuard,
    _manager_factory: Callable[..., AbstractAsyncContextManager[PinnedManagerAnchor]] = (
        pinned_manager_anchor
    ),
    _lock_acquirer: Callable[..., HeldProfileRecoveryLock] = acquire_profile_recovery_lock,
    _stopper: Callable[..., Awaitable[UnitStopResult]] = request_stop_exact_unit,
    _unit_observer: Callable[..., Awaitable[UnitObservation]] = observe_exact_unit,
    _subtree_observer: Callable[..., CgroupV2SubtreeSnapshot] = (
        observe_cgroup_v2_subtree_snapshot
    ),
    _inventory_observer: Callable[..., CgroupV2ProfileScopeInventory] = (
        observe_cgroup_v2_profile_scope_inventory
    ),
    _clock: Callable[[], datetime] | None = None,
    target_invocation_key: ProviderInvocationKey | None = None,
    _locked_result_consumer: _LockedResultConsumer | None = None,
    _authority_check: Callable[[], None] | None = None,
    _offline_composition: object | None = None,
    stored_boot_id: str | None = None,
    current_boot_id: str | None = None,
) -> AsyncIterator[ProcessUseRecoverySession]:
    """Recover every retained V2 process use for one profile under caller-owned fences.

    The caller supplies and holds the Runtime recovery fence. This coordinator grants no Product
    Runtime authority. Exact stop also requires the caller's RecoveryStopGuard. Without a target,
    unresolved records are handled as one profile batch. An exact Task target may be paired with a
    private consumer callback, which runs only after proof append/readback and while the profile
    recovery lock and caller fence remain held. The callback receives the held lock so a future
    admission-bound issuer can revalidate it at its own consumption boundary.
    """
    if type(capsule) is not RecoveryCapsuleV2:
        raise ProcessUseRecoveryError("recovery requires an exact V2 capsule")
    if (
        runtime_id != capsule.runtime_id
        or owner_generation != capsule.candidate_generation
        or recovery_fence is None
        or stop_guard is None
    ):
        raise ProcessUseRecoveryError("recovery identity, caller fence, or stop guard is invalid")
    if (target_invocation_key is None) != (_locked_result_consumer is None):
        raise ProcessUseRecoveryError(
            "exact Task invocation and lock-held result consumer must be supplied together"
        )
    if (
        target_invocation_key is not None
        and type(target_invocation_key) is not ProviderInvocationKey
    ):
        raise ProcessUseRecoveryError("target invocation key is invalid")
    if _authority_check is not None and not callable(_authority_check):
        raise ProcessUseRecoveryError("recovery authority check is invalid")
    if _offline_composition is not None:
        from agent_harness.runtime.product_offline_composition import (
            ProductOfflineComposition,
        )

        if type(_offline_composition) is not ProductOfflineComposition:
            raise ProcessUseRecoveryError("offline recovery composition is invalid")
        _manager_factory = _offline_composition.open_manager_anchor
        _stopper = _offline_composition.stop_exact_unit
        _unit_observer = _offline_composition.observe_exact_unit
        _subtree_observer = _offline_composition.observe_subtree
        _inventory_observer = _offline_composition.observe_profile_inventory

    def open_recorded_manager(
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        recorded_capsule: RecoveryCapsuleV2,
    ) -> AbstractAsyncContextManager[PinnedManagerAnchor]:
        if _manager_factory is pinned_manager_anchor:
            return pinned_manager_anchor(
                intent,
                parent,
                recorded_capsule,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        return _manager_factory(intent, parent, recorded_capsule)

    def observe_recorded_subtree(
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        recorded_capsule: RecoveryCapsuleV2,
    ) -> CgroupV2SubtreeSnapshot:
        if _subtree_observer is observe_cgroup_v2_subtree_snapshot:
            return observe_cgroup_v2_subtree_snapshot(
                intent,
                parent,
                recorded_capsule,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        return _subtree_observer(intent, parent, recorded_capsule)

    def observe_recorded_inventory(
        intent: CodexProcessUseIntentV2,
        parent: ProviderProcessUseIntent,
        recorded_capsule: RecoveryCapsuleV2,
    ) -> CgroupV2ProfileScopeInventory:
        if _inventory_observer is observe_cgroup_v2_profile_scope_inventory:
            return observe_cgroup_v2_profile_scope_inventory(
                intent,
                parent,
                recorded_capsule,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        return _inventory_observer(intent, parent, recorded_capsule)

    def check_authority() -> None:
        if _authority_check is not None:
            _authority_check()

    clock: Callable[[], datetime] = (lambda: datetime.now(UTC)) if _clock is None else _clock

    async with recovery_fence:
        check_authority()
        verify_capsule_physical_identities(
            capsule, stored_boot_id=stored_boot_id, current_boot_id=current_boot_id
        )
        check_authority()
        generation_records: tuple[_ValidatedRecord, ...] | None = None
        if target_invocation_key is None:
            records = _read_profile_records(
                journal,
                capsule,
                runtime_id,
                owner_generation,
                profile_id,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        else:
            check_authority()
            generation_records = _read_generation_records(
                journal,
                capsule,
                runtime_id,
                owner_generation,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
            check_authority()
            records = tuple(
                item for item in generation_records if item.intent.profile_id == profile_id
            )
        selected_records = records
        if target_invocation_key is not None:
            matches = tuple(
                item
                for item in generation_records or ()
                if isinstance(item.intent, TaskAttemptProcessUseIntentV2)
                and item.intent.invocation_key == target_invocation_key
            )
            if len(matches) != 1 or matches[0].intent.profile_id != profile_id:
                raise ProcessUseRecoveryError(
                    "exact Task invocation does not select one retained process use"
                )
            selected_records = matches
        pending = tuple(item for item in selected_records if not item.terminal)
        known_units = {item.intent.unit_name for item in records}
        initial_snapshots: dict[str, CgroupV2SubtreeSnapshot] = {}

        # Stop every known active unit, then establish an initial complete empty snapshot for
        # every unresolved record before contending on the inherited profile lock.
        for item in pending:
            check_authority()
            async with open_recorded_manager(item.intent, item.parent, capsule) as anchor:
                check_authority()
                check_authority()
                initial_unit = await _unit_observer(item.intent, item.parent, capsule, anchor)
                check_authority()
                if isinstance(initial_unit, UnitPresentActiveObservation):
                    if target_invocation_key is not None:
                        raise ProcessUseRecoveryError(
                            "exact Task recovery requires prior owner cleanup of the active unit"
                        )
                    stop_result = await _stopper(
                        item.intent,
                        item.parent,
                        capsule,
                        anchor,
                        stop_guard,
                        item.previous_observed,
                    )
                    if stop_result.unit_name != item.intent.unit_name:
                        raise ProcessUseRecoveryError("exact stopper returned a mismatched unit")
                post_stop = await _unit_observer(item.intent, item.parent, capsule, anchor)
                check_authority()
                _check_unit_observation(post_stop, item.intent)
                initial = observe_recorded_subtree(item.intent, item.parent, capsule)
                check_authority()
                _check_empty_snapshot(initial, item.intent, capsule)
                if post_stop.observed_at > initial.started_at:
                    raise ProcessUseRecoveryError(
                        "post-stop unit observation follows the initial cgroup snapshot"
                    )
                initial_snapshots[item.intent.process_use_id] = initial
            check_authority()

        appended: list[ProviderProcessUseEvent] = []
        evidences: dict[str, CodexProvenEmptyProcessUseV2] = {}
        final_snapshots: dict[str, CgroupV2SubtreeSnapshot] = {}
        with ExitStack() as resources:
            check_authority()
            profile_lock = resources.enter_context(_lock_acquirer(capsule, profile_id))
            profile_lock.revalidate()
            check_authority()
            for item in selected_records:
                check_authority()
                async with open_recorded_manager(item.intent, item.parent, capsule) as anchor:
                    check_authority()
                    check_authority()
                    manager_before = await anchor.revalidate()
                    check_authority()
                    check_authority()
                    before = await _unit_observer(item.intent, item.parent, capsule, anchor)
                    check_authority()
                    _check_unit_observation(before, item.intent)
                    filesystem = observe_recorded_subtree(item.intent, item.parent, capsule)
                    _check_empty_snapshot(filesystem, item.intent, capsule)
                    prior_snapshot = initial_snapshots.get(item.intent.process_use_id)
                    if prior_snapshot is not None and (
                        filesystem.cgroup2_mount_id != prior_snapshot.cgroup2_mount_id
                        or filesystem.cgroup2_mount_point_identity
                        != prior_snapshot.cgroup2_mount_point_identity
                    ):
                        raise ProcessUseRecoveryError(
                            "cgroup mount identity changed between snapshots"
                        )
                    after = await _unit_observer(item.intent, item.parent, capsule, anchor)
                    check_authority()
                    _check_unit_observation(after, item.intent)
                    _check_observation_bracket(before, filesystem, after)
                    manager_after = await anchor.revalidate()
                    check_authority()
                    if not _same_manager(manager_before, manager_after):
                        raise ProcessUseRecoveryError(
                            "manager identity changed during final checks"
                        )
                check_authority()
                if anchor.after is not None:
                    if not _same_manager(manager_after, anchor.after):
                        raise ProcessUseRecoveryError("manager identity changed before proof build")
                    manager_after = anchor.after
                final_snapshots[item.intent.process_use_id] = filesystem
                try:
                    evidence = _build_evidence(
                        item=item,
                        capsule=capsule,
                        manager_before=manager_before,
                        manager_after=manager_after,
                        unit_before=before,
                        filesystem=filesystem,
                        unit_after=after,
                    )
                    checked_evidence = validate_proven_empty_process_use(
                        evidence,
                        item.parent,
                        item.intent,
                        capsule,
                        item.previous_observed,
                        stored_boot_id=stored_boot_id,
                        current_boot_id=current_boot_id,
                    )
                    if type(checked_evidence) is not CodexProvenEmptyProcessUseV2:
                        raise ValueError("fresh PROVEN_EMPTY evidence must be V2")
                    evidence = checked_evidence
                    if item.terminal and item.previous_observed is None:
                        if item.previous_proven_empty is None:
                            raise ValueError(
                                "terminal history has no retained PROVEN_EMPTY evidence"
                            )
                        _validate_direct_terminal_identity(evidence, item.previous_proven_empty)
                except (TypeError, ValueError) as error:
                    raise ProcessUseRecoveryError(
                        "fresh profile observations do not match retained process-use history"
                    ) from error
                evidences[item.intent.process_use_id] = evidence

            inventory_intent = records[0]
            check_authority()
            async with open_recorded_manager(
                inventory_intent.intent, inventory_intent.parent, capsule
            ) as inventory_anchor:
                check_authority()
                check_authority()
                await inventory_anchor.revalidate()
                check_authority()
                inventory = observe_recorded_inventory(
                    inventory_intent.intent, inventory_intent.parent, capsule
                )
                check_authority()
                await inventory_anchor.revalidate()
                check_authority()
            check_authority()
            if inventory.profile_id != profile_id or any(
                entry.unit_name not in known_units for entry in inventory.entries
            ):
                raise ProcessUseRecoveryError(
                    "profile scope inventory contains an unknown or unmatched unit"
                )
            for filesystem in final_snapshots.values():
                if (
                    inventory.cgroup2_mount_id != filesystem.cgroup2_mount_id
                    or inventory.cgroup2_mount_point_identity
                    != filesystem.cgroup2_mount_point_identity
                ):
                    raise ProcessUseRecoveryError("profile inventory mount differs from snapshots")

            # Ensure no history changed after the initial full-page validation. Terminal records
            # stay terminal; newly appended proofs are re-read and validated on the next pass.
            check_authority()
            latest_records = (
                _read_generation_records(
                    journal,
                    capsule,
                    runtime_id,
                    owner_generation,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
                if generation_records is not None
                else _read_profile_records(
                    journal,
                    capsule,
                    runtime_id,
                    owner_generation,
                    profile_id,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
            )
            check_authority()
            expected_records = generation_records if generation_records is not None else records
            if latest_records != expected_records:
                raise ProcessUseRecoveryError("profile process-use history changed during recovery")

            for item in pending:
                process_use_id = item.intent.process_use_id
                event_input: ProviderProcessUseEventInput = proven_empty_event_input(
                    item.record,
                    item.parent,
                    item.intent,
                    capsule,
                    evidences[process_use_id],
                    clock(),
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
                check_authority()
                profile_lock.revalidate()
                check_authority()
                stored = journal.append_process_use_event(event_input)
                check_authority()
                if (
                    stored.process_use_id != event_input.process_use_id
                    or stored.sequence != event_input.sequence
                    or stored.event_kind != "PROVEN_EMPTY"
                    or stored.event_payload != event_input.event_payload
                    or stored.recorded_at != event_input.recorded_at
                    or stored.event_digest != hashlib.sha256(event_input.event_payload).hexdigest()
                ):
                    raise ProcessUseRecoveryError("PROVEN_EMPTY append acknowledgement differs")
                check_authority()
                readback = journal.get_process_use(process_use_id)
                check_authority()
                if (
                    readback is None
                    or readback.intent != item.parent
                    or len(readback.events) != len(item.record.events) + 1
                    or readback.events[:-1] != item.record.events
                    or readback.events[-1] != stored
                ):
                    raise ProcessUseRecoveryError("PROVEN_EMPTY append readback differs")
                appended.append(stored)

            if generation_records is not None:
                check_authority()
                post_append_records = _read_generation_records(
                    journal,
                    capsule,
                    runtime_id,
                    owner_generation,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
                check_authority()
                expected_record_map = {
                    item.record.intent.process_use_id: item.record for item in generation_records
                }
                for item in pending:
                    stored = next(
                        event
                        for event in appended
                        if event.process_use_id == item.intent.process_use_id
                    )
                    expected_record_map[item.intent.process_use_id] = item.record.model_copy(
                        update={"events": (*item.record.events, stored)}
                    )
                if len(post_append_records) != len(expected_record_map) or any(
                    expected_record_map.get(item.record.intent.process_use_id) != item.record
                    for item in post_append_records
                ):
                    raise ProcessUseRecoveryError(
                        "generation process-use history changed during proof persistence"
                    )

            result = ProcessUseRecoveryResult(
                events=tuple(appended),
                recovered_process_use_ids=tuple(event.process_use_id for event in appended),
                already_proven_empty_ids=tuple(
                    item.intent.process_use_id for item in selected_records if item.terminal
                ),
                profile_inventory=inventory,
            )
            if _locked_result_consumer is not None:
                check_authority()
                profile_lock.revalidate()
                consumed = await _locked_result_consumer(result, profile_lock)
                check_authority()
                profile_lock.revalidate()
                if not consumed:
                    raise ProcessUseRecoveryError(
                        "lock-held proof consumer refused the recovery result"
                    )
            check_authority()
            yield ProcessUseRecoverySession(
                result=result,
                profile_lock=profile_lock,
                journal_records=tuple(item.record for item in post_append_records)
                if generation_records is not None
                else (),
            )
            check_authority()
