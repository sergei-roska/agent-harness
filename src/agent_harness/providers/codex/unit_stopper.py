"""Standalone offline-tested stop request for one verified Codex scope unit."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Any, Literal, Protocol

from agent_harness.contracts.common import ContractModel
from agent_harness.providers.codex.manager_context import (
    ExactUnitStopUncertainError,
    PinnedManagerAnchor,
    same_retained_manager_identity,
)
from agent_harness.providers.codex.process_use import (
    CodexObservedProcessUseV2,
    CodexProcessUseIntentV2,
    QuotaObservationProcessUseIntentV2,
    TaskAttemptProcessUseIntentV2,
    UnitAbsentObservation,
    UnitObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
    validate_observed_process_use_v2,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.providers.codex.unit_observer import (
    ExactUnitObservationError,
    observe_exact_unit,
)
from agent_harness.state.invocations import ProviderProcessUseIntent


class RecoveryStopGuard(Protocol):
    """Caller-owned gate for already established Runtime recovery authority facts."""

    def hold_stop(
        self,
        *,
        runtime_id: str,
        owner_generation: int,
        capsule_digest: str,
        process_use_id: str,
    ) -> AbstractAsyncContextManager[None]:
        """Acquire and hold the exact owner/launcher fence through the stop attempt."""


class UnitStopResult(ContractModel):
    """Command outcome only; COMMAND_COMPLETED does not establish a stopped process boundary."""

    status: Literal["NO_STOP", "COMMAND_COMPLETED", "COMMAND_UNCERTAIN"]
    unit_name: str
    invocation_id: str | None = None


def _active_identity(
    observation: UnitObservation,
    intent: CodexProcessUseIntentV2,
) -> UnitPresentActiveObservation:
    if not isinstance(observation, UnitPresentActiveObservation):
        raise ExactUnitObservationError("exact unit is not in the supported active/running state")
    expected_description = (
        f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
        f"capsule={intent.capsule_digest}"
    )
    if (
        observation.unit_id != intent.unit_name
        or observation.unit_name != intent.unit_name
        or observation.description != expected_description
        or observation.slice != "codex.slice"
        or observation.control_group != intent.expected_control_group
    ):
        raise ExactUnitObservationError("active unit identity differs from the stop intent")
    return observation


def _matching_terminal_identity(
    observation: UnitObservation,
    intent: CodexProcessUseIntentV2,
    observed: CodexObservedProcessUseV2 | None,
    active_baseline: UnitPresentActiveObservation | None = None,
) -> UnitAbsentObservation | UnitPresentStoppedObservation | UnitPresentStoppedPrunedObservation:
    if isinstance(observation, UnitAbsentObservation):
        if observation.unit_name != intent.unit_name:
            raise ExactUnitObservationError("absent unit differs from the exact stop intent")
        return observation
    if not isinstance(
        observation, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)
    ):
        raise ExactUnitObservationError("exact unit is not in a matching terminal state")
    expected_description = (
        f"agent-harness-process-use={intent.process_use_id};token={intent.launch_token};"
        f"capsule={intent.capsule_digest}"
    )
    if (
        observation.unit_id != intent.unit_name
        or observation.unit_name != intent.unit_name
        or observation.description != expected_description
        or observation.slice != intent.unit_slice
        or (observed is not None and observation.invocation_id != observed.invocation_id)
        or (
            active_baseline is not None
            and observation.invocation_id != active_baseline.invocation_id
        )
        or (
            isinstance(observation, UnitPresentStoppedObservation)
            and observation.control_group
            != (
                observed.control_group
                if observed is not None
                else active_baseline.control_group
                if active_baseline is not None
                else intent.expected_control_group
            )
        )
    ):
        raise ExactUnitObservationError("terminal unit differs from the retained OBSERVED identity")
    return observation


async def request_stop_exact_unit(
    intent: CodexProcessUseIntentV2,
    parent: ProviderProcessUseIntent,
    capsule: RecoveryCapsuleV2,
    anchor: PinnedManagerAnchor,
    guard: RecoveryStopGuard,
    observed: CodexObservedProcessUseV2 | None = None,
) -> UnitStopResult:
    """Request stop only for one exact active scope; this does not prove that stop succeeded."""
    if (
        type(intent) not in (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2)
        or type(capsule) is not RecoveryCapsuleV2
        or type(anchor) is not PinnedManagerAnchor
    ):
        raise TypeError("exact-unit stop requires concrete V2 intent, capsule and anchor")
    checked = validate_process_use_intent(intent, parent, capsule)
    if anchor.capsule_digest != capsule_sha256(capsule):
        raise ExactUnitObservationError("manager anchor is bound to another recovery capsule")
    anchor._validate_stop_unit(checked.unit_name)
    verify_capsule_physical_identities(
        capsule,
        stored_boot_id=anchor._manager_root_stored_boot_id,
        current_boot_id=anchor._manager_root_current_boot_id,
    )
    if observed is not None:
        observed = validate_observed_process_use_v2(observed, parent, checked, capsule)

    first = await observe_exact_unit(checked, parent, capsule, anchor)
    if isinstance(
        first,
        (
            UnitAbsentObservation,
            UnitPresentStoppedObservation,
            UnitPresentStoppedPrunedObservation,
        ),
    ):
        _matching_terminal_identity(first, checked, observed)
        return UnitStopResult(status="NO_STOP", unit_name=checked.unit_name)
    initial_active = _active_identity(first, checked)
    if observed is not None and (
        initial_active.invocation_id != observed.invocation_id
        or initial_active.control_group != observed.control_group
    ):
        raise ExactUnitObservationError("fresh unit identity differs from retained OBSERVED event")

    # The guard fences launchers before this last observation and remains held through stop.
    guard_context = guard.hold_stop(
        runtime_id=checked.runtime_id,
        owner_generation=checked.owner_generation,
        capsule_digest=checked.capsule_digest,
        process_use_id=checked.process_use_id,
    )
    async with guard_context:
        await anchor.revalidate()
        final = await observe_exact_unit(checked, parent, capsule, anchor)
        await anchor.revalidate()
        if isinstance(final, UnitAbsentObservation):
            _matching_terminal_identity(final, checked, observed)
            return UnitStopResult(status="NO_STOP", unit_name=checked.unit_name)
        if isinstance(final, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)):
            _matching_terminal_identity(final, checked, observed, active_baseline=initial_active)
            return UnitStopResult(
                status="NO_STOP",
                unit_name=checked.unit_name,
                invocation_id=final.invocation_id,
            )
        final_active = _active_identity(final, checked)
        if (
            final_active.invocation_id != initial_active.invocation_id
            or final_active.control_group != initial_active.control_group
        ):
            raise ExactUnitObservationError("exact unit identity changed before stop")
        if observed is not None and (
            final_active.invocation_id != observed.invocation_id
            or final_active.control_group != observed.control_group
        ):
            raise ExactUnitObservationError(
                "final unit identity differs from retained OBSERVED event"
            )

        await anchor._stop_exact_unit(checked.unit_name)
        await anchor.revalidate()
        return UnitStopResult(
            status="COMMAND_COMPLETED",
            unit_name=checked.unit_name,
            invocation_id=final_active.invocation_id,
        )


async def _request_stop_active_exact_unit(
    guard: object,
    anchor: PinnedManagerAnchor,
    *,
    _unit_observer: Any = observe_exact_unit,
) -> UnitStopResult:
    """Stop one OBSERVED unit under the Product coordinator's active owner guard."""
    from agent_harness.runtime.product_owner_operation import (
        _is_owner_issued_active_cleanup_guard,
        _ProductOwnerActiveCleanupGuard,
    )

    if type(
        guard
    ) is not _ProductOwnerActiveCleanupGuard or not _is_owner_issued_active_cleanup_guard(guard):
        raise TypeError("active exact-unit stop requires Product owner-issued authority")
    if type(anchor) is not PinnedManagerAnchor:
        raise TypeError("active exact-unit stop requires a pinned manager anchor")
    evidence, pins = guard._stop_facts()
    intent = evidence.typed_intent
    parent = evidence.process_use_record.intent
    capsule = pins.capsule
    observed = evidence.observed
    if (
        type(intent) not in (TaskAttemptProcessUseIntentV2, QuotaObservationProcessUseIntentV2)
        or type(capsule) is not RecoveryCapsuleV2
        or anchor.capsule_digest != pins.capsule_digest
    ):
        raise ExactUnitObservationError("active stop evidence differs from its owner pins")
    checked = validate_process_use_intent(intent, parent, capsule)
    observed = validate_observed_process_use_v2(observed, parent, checked, capsule)
    if not same_retained_manager_identity(anchor.before, pins.manager_anchor_identity):
        raise ExactUnitObservationError("live manager anchor differs from retained identity")
    anchor._validate_stop_unit(checked.unit_name)
    verify_capsule_physical_identities(capsule)

    await guard.revalidate(anchor)
    first = await _unit_observer(checked, parent, capsule, anchor)
    if isinstance(first, UnitAbsentObservation):
        await guard.revalidate(anchor)
        if first.unit_name != checked.unit_name:
            raise ExactUnitObservationError("absent unit differs from the exact stop intent")
        return UnitStopResult(status="NO_STOP", unit_name=checked.unit_name)
    if isinstance(first, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)):
        _matching_terminal_identity(first, checked, observed)
        await guard.revalidate(anchor)
        return UnitStopResult(
            status="NO_STOP",
            unit_name=checked.unit_name,
            invocation_id=first.invocation_id,
        )
    initial_active = _active_identity(first, checked)
    if (
        initial_active.invocation_id != observed.invocation_id
        or initial_active.control_group != observed.control_group
    ):
        raise ExactUnitObservationError("fresh unit differs from retained OBSERVED identity")

    await guard.revalidate(anchor)
    final = await _unit_observer(checked, parent, capsule, anchor)
    await guard.revalidate(anchor)
    if isinstance(final, UnitAbsentObservation):
        if final.unit_name != checked.unit_name:
            raise ExactUnitObservationError("absent unit differs from the exact stop intent")
        return UnitStopResult(status="NO_STOP", unit_name=checked.unit_name)
    if isinstance(final, (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation)):
        _matching_terminal_identity(final, checked, observed)
        return UnitStopResult(
            status="NO_STOP",
            unit_name=checked.unit_name,
            invocation_id=final.invocation_id,
        )
    final_active = _active_identity(final, checked)
    if (
        final_active.invocation_id != initial_active.invocation_id
        or final_active.control_group != initial_active.control_group
        or final_active.invocation_id != observed.invocation_id
        or final_active.control_group != observed.control_group
    ):
        raise ExactUnitObservationError("exact unit identity changed before stop")
    guard._mark_stop_attempted()
    try:
        await anchor._stop_exact_unit(checked.unit_name)
    except ExactUnitStopUncertainError:
        await guard.revalidate(anchor)
        terminal = await _unit_observer(checked, parent, capsule, anchor)
        await guard.revalidate(anchor)
        if isinstance(terminal, UnitAbsentObservation):
            if terminal.unit_name != checked.unit_name:
                raise ExactUnitObservationError("absent unit differs from the exact stop intent")
        else:
            _matching_terminal_identity(terminal, checked, observed)
        return UnitStopResult(
            status="COMMAND_UNCERTAIN",
            unit_name=checked.unit_name,
            invocation_id=(
                terminal.invocation_id
                if isinstance(
                    terminal,
                    (UnitPresentStoppedObservation, UnitPresentStoppedPrunedObservation),
                )
                else observed.invocation_id
            ),
        )
    await guard.revalidate(anchor)
    return UnitStopResult(
        status="COMMAND_COMPLETED",
        unit_name=checked.unit_name,
        invocation_id=final_active.invocation_id,
    )
