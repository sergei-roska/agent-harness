"""Offline strict Codex process-use intent and observation payload tests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError
from test_codex_recovery_capsule import _make_capsule, _make_v2_capsule

from agent_harness.contracts import RunScope
from agent_harness.providers.codex.process_use import (
    INITIAL_CGROUP_NAMESPACE_INODE,
    CgroupSubtreePopulatedEmpty,
    CodexManagerNamespace,
    CodexObservedProcessUse,
    CodexObservedProcessUseV2,
    CodexProvenEmptyProcessUse,
    CodexProvenEmptyProcessUseV2,
    NamespaceDeviceInode,
    QuotaObservationProcessUseIntent,
    QuotaObservationProcessUseIntentV2,
    TaskAttemptProcessUseIntent,
    TaskAttemptProcessUseIntentV2,
    UnitAbsentObservation,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    UnitPresentStoppedPrunedObservation,
    _validate_capsule,
    canonical_process_use_intent_bytes,
    canonical_process_use_intent_v2_bytes,
    decode_observed_process_use,
    decode_observed_process_use_v2,
    decode_process_use_intent,
    decode_process_use_intent_v2,
    decode_proven_empty_process_use,
    encode_observed_process_use,
    encode_observed_process_use_v2,
    encode_process_use_intent,
    encode_process_use_intent_v2,
    encode_proven_empty_process_use,
    expected_unit_description,
    new_process_use_unit_identity,
    observed_event_input,
    proven_empty_event_input,
    validate_observed_process_use,
    validate_observed_process_use_v2,
    validate_process_use_intent,
    validate_proven_empty_process_use,
    validate_unbound_process_use_intent_v1,
)
from agent_harness.providers.codex.recovery_capsule import (
    PhysicalIdentity,
    RecoveryCapsule,
    RecoveryCapsuleV2,
    capsule_sha256,
)
from agent_harness.state import ProviderInvocationKey
from agent_harness.state.invocations import (
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUseRecord,
)

NOW = datetime(2026, 11, 7, 12, tzinfo=UTC)


def _typed_intent(capsule: RecoveryCapsule) -> TaskAttemptProcessUseIntent:
    identity = new_process_use_unit_identity("alpha")
    profile = capsule.profiles[0]
    return TaskAttemptProcessUseIntent(
        purpose="TASK_ATTEMPT",
        process_use_id=identity.process_use_id,
        runtime_id=capsule.runtime_id,
        owner_generation=capsule.candidate_generation,
        capsule_digest=capsule_sha256(capsule),
        provider_id="provider.codex",
        profile_id=profile.profile_id,
        unit_name=identity.unit_name,
        launch_token=identity.launch_token,
        profile_root=profile.profile_root,
        profile_lock=profile.lock,
        manager_namespace=CodexManagerNamespace(
            user_manager=capsule.user_manager,
            runtime_uid=capsule.runtime_uid,
            runtime_dir=capsule.runtime_dir,
            cgroup_root=capsule.cgroup_root,
        ),
        expected_executables=tuple(
            item
            for item in capsule.executables
            if item.name in ("codex", "env", "systemctl", "systemd_run")
        ),
        invocation_key=ProviderInvocationKey(
            scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            attempt_id="attempt.one",
            request_id="request.one",
        ),
    )


def _parent(
    intent: TaskAttemptProcessUseIntent | QuotaObservationProcessUseIntent,
    payload: bytes | None = None,
) -> ProviderProcessUseIntent:
    return ProviderProcessUseIntent(
        process_use_id=intent.process_use_id,
        runtime_id=intent.runtime_id,
        owner_generation=intent.owner_generation,
        capsule_digest=intent.capsule_digest,
        provider_id=intent.provider_id,
        profile_id=intent.profile_id,
        unit_name=intent.unit_name,
        intent_payload=payload or canonical_process_use_intent_bytes(intent),
        intent_at=NOW,
    )


def _observation(
    intent: (
        TaskAttemptProcessUseIntent
        | QuotaObservationProcessUseIntent
        | TaskAttemptProcessUseIntentV2
        | QuotaObservationProcessUseIntentV2
    ),
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUse:
    return CodexObservedProcessUse(
        process_use_id=intent.process_use_id,
        runtime_id=intent.runtime_id,
        owner_generation=intent.owner_generation,
        capsule_digest=intent.capsule_digest,
        provider_id=intent.provider_id,
        profile_id=intent.profile_id,
        unit_name=intent.unit_name,
        manager_namespace=CodexManagerNamespace(
            user_manager=capsule.user_manager,
            runtime_uid=capsule.runtime_uid,
            runtime_dir=capsule.runtime_dir,
            cgroup_root=capsule.cgroup_root,
        ),
        unit_description=expected_unit_description(
            intent.process_use_id, intent.launch_token, intent.capsule_digest
        ),
        invocation_id="0123456789abcdef0123456789abcdef",
        control_group="/user.slice/user-1000.slice/user@1000.service/app.slice/agent.scope",
    )


def _manager_root_identity(capsule: RecoveryCapsule, root: str) -> PhysicalIdentity:
    return PhysicalIdentity(
        path=f"{capsule.cgroup_root.path.rstrip('/')}{root}",
        kind="directory",
        device=capsule.cgroup_root.device,
        inode=capsule.cgroup_root.inode + 1,
        owner_uid=capsule.cgroup_root.owner_uid,
        mode=capsule.cgroup_root.mode,
    )


def _typed_intent_v2(capsule: RecoveryCapsule) -> TaskAttemptProcessUseIntentV2:
    base = _typed_intent(capsule)
    root = f"/user.slice/user-{capsule.runtime_uid}.slice/user@{capsule.runtime_uid}.service"
    data = base.model_dump(mode="python")
    data.update(
        {
            "payload_version": 2,
            "resolver_version": 1,
            "unit_slice": "codex.slice",
            "manager_control_group_root": root,
            "manager_control_group_root_identity": _manager_root_identity(capsule, root),
            "unit_component": base.unit_name,
            "expected_control_group": f"{root}/codex.slice/{base.unit_name}",
            "expected_executables": capsule.executables,
        }
    )
    return TaskAttemptProcessUseIntentV2.model_validate(data)


def _parent_v2(
    intent: TaskAttemptProcessUseIntentV2 | QuotaObservationProcessUseIntentV2,
) -> ProviderProcessUseIntent:
    return ProviderProcessUseIntent(
        process_use_id=intent.process_use_id,
        runtime_id=intent.runtime_id,
        owner_generation=intent.owner_generation,
        capsule_digest=intent.capsule_digest,
        provider_id=intent.provider_id,
        profile_id=intent.profile_id,
        unit_name=intent.unit_name,
        intent_payload=canonical_process_use_intent_v2_bytes(intent),
        intent_at=NOW,
    )


def _process_use_record(
    parent: ProviderProcessUseIntent,
    events: tuple[ProviderProcessUseEvent, ...] = (),
) -> ProviderProcessUseRecord:
    return ProviderProcessUseRecord(
        intent=parent,
        intent_digest=hashlib.sha256(parent.intent_payload).hexdigest(),
        events=events,
    )


def _stored_process_use_event(event: ProviderProcessUseEventInput) -> ProviderProcessUseEvent:
    return ProviderProcessUseEvent(
        process_use_id=event.process_use_id,
        sequence=event.sequence,
        event_kind=event.event_kind,
        event_payload=event.event_payload,
        event_digest=hashlib.sha256(event.event_payload).hexdigest(),
        recorded_at=event.recorded_at,
    )


def _observation_v2(
    intent: TaskAttemptProcessUseIntentV2,
    capsule: RecoveryCapsule,
) -> CodexObservedProcessUseV2:
    base = _observation(intent, capsule).model_dump(mode="python")
    base.update(
        {
            "payload_version": 2,
            "resolver_version": intent.resolver_version,
            "unit_slice": intent.unit_slice,
            "manager_control_group_root": intent.manager_control_group_root,
            "manager_control_group_root_identity": intent.manager_control_group_root_identity,
            "unit_component": intent.unit_component,
            "expected_control_group": intent.expected_control_group,
            "control_group": intent.expected_control_group,
        }
    )
    return CodexObservedProcessUseV2.model_validate(base)


def _present_unit_observation(
    intent: TaskAttemptProcessUseIntentV2,
    observed_at: datetime,
    **updates: object,
) -> UnitPresentStoppedObservation:
    base: dict[str, object] = {
        "status": "PRESENT_STOPPED",
        "unit_id": intent.unit_name,
        "unit_name": intent.unit_name,
        "description": expected_unit_description(
            intent.process_use_id, intent.launch_token, intent.capsule_digest
        ),
        "slice": "codex.slice",
        "invocation_id": "0123456789abcdef0123456789abcdef",
        "control_group": intent.expected_control_group,
        "load_state": "loaded",
        "active_state": "inactive",
        "sub_state": "dead",
        "job_id": 0,
        "job_path": "/",
        "observed_at": observed_at,
    }
    base.update(updates)
    return UnitPresentStoppedObservation.model_validate(base)


def _pruned_unit_observation(
    intent: TaskAttemptProcessUseIntentV2,
    observed_at: datetime,
    **updates: object,
) -> UnitPresentStoppedPrunedObservation:
    base = _present_unit_observation(intent, observed_at).model_dump(mode="python")
    base.update({"status": "PRESENT_STOPPED_PRUNED", "control_group": ""})
    base.update(updates)
    return UnitPresentStoppedPrunedObservation.model_validate(base)


def _empty_evidence_base(
    intent: TaskAttemptProcessUseIntentV2,
    capsule: RecoveryCapsule,
    *,
    previous_observed: CodexObservedProcessUseV2 | None = None,
) -> dict[str, object]:
    before = NOW
    check_start = NOW + timedelta(seconds=1)
    check_end = NOW + timedelta(seconds=2)
    after = NOW + timedelta(seconds=3)
    root = intent.manager_control_group_root
    cgroup = intent.expected_control_group
    service_name = f"user@{capsule.runtime_uid}.service"
    base: dict[str, object] = {
        "process_use_id": intent.process_use_id,
        "runtime_id": intent.runtime_id,
        "owner_generation": intent.owner_generation,
        "capsule_digest": intent.capsule_digest,
        "provider_id": intent.provider_id,
        "profile_id": intent.profile_id,
        "unit_name": intent.unit_name,
        "manager_namespace": intent.manager_namespace,
        "intent_payload_version": 2,
        "resolver_version": 1,
        "unit_slice": "codex.slice",
        "manager_control_group_root": root,
        "manager_control_group_root_identity_before": intent.manager_control_group_root_identity,
        "manager_control_group_root_identity_after": intent.manager_control_group_root_identity,
        "unit_component": intent.unit_component,
        "expected_control_group": cgroup,
        "transition": (
            "OBSERVED_TO_PROVEN_EMPTY"
            if previous_observed is not None
            else "INTENT_TO_PROVEN_EMPTY"
        ),
        "manager_endpoint": "local-system-manager",
        "manager_user_unit_name": service_name,
        "user_service_unit_name": service_name,
        "manager_control_group": root,
        "user_service_control_group": root,
        "user_service_main_pid": 1234,
        "main_pid_before": 1234,
        "main_pid_after": 1234,
        "main_pid_start_time_before": 98765,
        "main_pid_start_time_after": 98765,
        "proc_main_pid_cgroup": f"{root}/init.scope",
        "cgroup2_filesystem": "cgroup2",
        "cgroup2_mount_root": "/",
        "cgroup2_mount_id": 72,
        "cgroup2_mount_point_identity": capsule.cgroup_root,
        "pinned_cgroup_root_identity": capsule.cgroup_root,
        "unit_observation_before": UnitAbsentObservation(
            status="ABSENT", unit_name=intent.unit_name, load_state="not-found", observed_at=before
        ),
        "filesystem_check_started_at": check_start,
        "filesystem_check_completed_at": check_end,
        "subtree_result": CgroupSubtreePopulatedEmpty(
            status="POPULATED", control_group=cgroup, populated=0
        ),
        "unit_observation_after": UnitAbsentObservation(
            status="ABSENT", unit_name=intent.unit_name, load_state="not-found", observed_at=after
        ),
        "previous_observed_invocation_id": (
            previous_observed.invocation_id if previous_observed is not None else None
        ),
        "previous_observed_control_group": (
            previous_observed.control_group if previous_observed is not None else None
        ),
    }
    return base


def _empty_evidence(
    intent: TaskAttemptProcessUseIntentV2,
    capsule: RecoveryCapsule,
    *,
    previous_observed: CodexObservedProcessUseV2 | None = None,
    **updates: object,
) -> CodexProvenEmptyProcessUseV2:
    """V2 evidence from the unprivileged manager-root attestation (the only writable version)."""
    base = _empty_evidence_base(intent, capsule, previous_observed=previous_observed)
    base.update(
        {
            "evidence_version": 2,
            "attestation_version": 1,
            "observer_cgroup_namespace": NamespaceDeviceInode(
                device=4, inode=INITIAL_CGROUP_NAMESPACE_INODE
            ),
            "observer_mount_namespace": NamespaceDeviceInode(device=4, inode=4026531840),
            "user_manager_init_scope_control_group": (
                f"{intent.manager_control_group_root}/init.scope"
            ),
            "mount_id_set_sha256": hashlib.sha256(b"1\n2\n").hexdigest(),
            "mount_count": 2,
            "mountinfo_attempts": 1,
            "attested_cgroup2_mount_id": 72,
            "manager_peer_binding": "NONE",
        }
    )
    base.update(updates)
    return CodexProvenEmptyProcessUseV2.model_validate(base)


def _empty_evidence_v1(
    intent: TaskAttemptProcessUseIntentV2,
    capsule: RecoveryCapsule,
    *,
    previous_observed: CodexObservedProcessUseV2 | None = None,
    **updates: object,
) -> CodexProvenEmptyProcessUse:
    """Frozen V1 evidence, constructible only to exercise read-only compatibility."""
    base = _empty_evidence_base(intent, capsule, previous_observed=previous_observed)
    base.update(
        {
            "manager_cgroup_namespace": NamespaceDeviceInode(device=4, inode=4026531837),
            "observer_cgroup_namespace": NamespaceDeviceInode(device=4, inode=4026531837),
            "manager_mount_namespace": NamespaceDeviceInode(device=4, inode=4026531840),
            "observer_mount_namespace": NamespaceDeviceInode(device=4, inode=4026531840),
        }
    )
    base.update(updates)
    return CodexProvenEmptyProcessUse.model_validate(base)


def test_task_intent_and_observed_payload_round_trip_with_exact_bindings(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    encoded_intent = encode_process_use_intent(intent, parent, capsule)
    assert encoded_intent == canonical_process_use_intent_bytes(intent)
    assert decode_process_use_intent(encoded_intent, parent, capsule) == intent

    observation = _observation(intent, capsule)
    encoded_observation = encode_observed_process_use(observation, parent, intent, capsule)
    assert decode_observed_process_use(encoded_observation, parent, intent, capsule) == observation
    event = observed_event_input(observation, parent, intent, capsule, NOW)
    assert event.event_kind == "OBSERVED"
    assert event.sequence == 1
    assert event.event_payload == encoded_observation


def test_v2_intent_and_observed_bind_exact_locator_without_upgrading_v1(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    v1_intent = _typed_intent(capsule)
    v1_parent = _parent(v1_intent)
    v1_encoded = encode_process_use_intent(v1_intent, v1_parent, capsule)
    decoded_v1 = decode_process_use_intent(v1_encoded, v1_parent, capsule)
    assert not hasattr(decoded_v1, "expected_control_group")
    assert not hasattr(decoded_v1, "manager_control_group_root_identity")
    with pytest.raises((TypeError, ValueError)):
        validate_process_use_intent(cast(Any, decoded_v1), v1_parent, capsule)

    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    encoded = encode_process_use_intent_v2(intent, parent, capsule)
    assert encoded == canonical_process_use_intent_v2_bytes(intent)
    assert decode_process_use_intent_v2(encoded, parent, capsule) == intent
    assert validate_process_use_intent(intent, parent, capsule) == intent

    observed = _observation_v2(intent, capsule)
    encoded_observed = encode_observed_process_use_v2(observed, parent, intent, capsule)
    assert decode_observed_process_use_v2(encoded_observed, parent, intent, capsule) == observed
    assert validate_observed_process_use_v2(observed, parent, intent, capsule) == observed


def test_v2_capsule_survives_process_use_intent_revalidation(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)

    assert validate_process_use_intent(intent, parent, capsule) == intent
    checked = _validate_capsule(capsule)
    assert type(checked) is RecoveryCapsuleV2
    assert checked.observer_protocol == capsule.observer_protocol
    assert checked.busctl_path == capsule.busctl_path
    assert checked.executables == capsule.executables


def test_capsule_revalidation_rejects_unrecognized_subclasses(tmp_path: Path) -> None:
    class UnsupportedCapsule(RecoveryCapsule):
        unsupported_marker: str = "unsupported"

    capsule = _make_capsule(tmp_path)
    unsupported = UnsupportedCapsule.model_validate(capsule.model_dump(mode="python"))
    with pytest.raises(TypeError, match="must be a RecoveryCapsule"):
        _validate_capsule(unsupported)


def test_v2_quota_intent_keeps_distinct_identity_and_locator(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    task = _typed_intent_v2(capsule)
    data = task.model_dump(mode="python")
    data.pop("invocation_key")
    data.update(
        {
            "purpose": "QUOTA_OBSERVATION",
            "quota_observation_id": "quota.observation.v2",
        }
    )
    intent = QuotaObservationProcessUseIntentV2.model_validate(data)
    parent = _parent_v2(intent)
    assert (
        decode_process_use_intent_v2(
            encode_process_use_intent_v2(intent, parent, capsule), parent, capsule
        )
        == intent
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("unit_slice", "other.slice"),
        ("expected_control_group", "/wrong/codex.slice/unit.scope"),
        ("expected_control_group", ""),
        ("unit_component", "other.scope"),
    ],
)
def test_v2_intent_rejects_unsupported_or_mismatched_locator(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    with pytest.raises(ValueError):
        validate_process_use_intent(intent.model_copy(update={field: value}), parent, capsule)


@pytest.mark.parametrize("field,value", [("path", "replacement-root"), ("device", 999)])
def test_v2_intent_manager_root_identity_is_relative_to_pinned_capsule_root(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    wrong_identity = intent.manager_control_group_root_identity.model_copy(
        update={field: (f"{capsule.cgroup_root.path}/{value}" if field == "path" else value)}
    )
    changed = intent.model_copy(update={"manager_control_group_root_identity": wrong_identity})
    parent = _parent_v2(changed)
    with pytest.raises(ValueError, match="manager-root identity"):
        validate_process_use_intent(changed, parent, capsule)


def test_v2_intent_and_observed_require_manager_root_identity(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    intent_data = intent.model_dump(mode="python")
    intent_data.pop("manager_control_group_root_identity")
    with pytest.raises(ValidationError):
        TaskAttemptProcessUseIntentV2.model_validate(intent_data)

    observed_data = _observation_v2(intent, capsule).model_dump(mode="python")
    observed_data.pop("manager_control_group_root_identity")
    with pytest.raises(ValidationError):
        CodexObservedProcessUseV2.model_validate(observed_data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("device", 999),
        ("inode", 999),
        ("owner_uid", 999),
        ("mode", 0o701),
        ("path", "/different/cgroup/root"),
    ],
)
def test_v2_observed_binds_manager_root_identity_exactly(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    wrong_root = observed.manager_control_group_root_identity.model_copy(update={field: value})
    changed = observed.model_copy(update={"manager_control_group_root_identity": wrong_root})
    with pytest.raises(ValueError):
        validate_observed_process_use_v2(changed, parent, intent, capsule)


def test_proven_empty_supports_direct_and_observed_followup_round_trips(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    direct = _empty_evidence(intent, capsule)
    assert validate_proven_empty_process_use(direct, parent, intent, capsule, None) == direct
    encoded_direct = encode_proven_empty_process_use(direct, parent, intent, capsule, None)
    assert decode_proven_empty_process_use(encoded_direct, parent, intent, capsule, None) == direct
    assert direct.transition == "INTENT_TO_PROVEN_EMPTY"

    observed = _observation_v2(intent, capsule)
    followup = _empty_evidence(intent, capsule, previous_observed=observed)
    assert followup.transition == "OBSERVED_TO_PROVEN_EMPTY"
    encoded_followup = encode_proven_empty_process_use(
        followup, parent, intent, capsule, previous_observed=observed
    )
    assert (
        decode_proven_empty_process_use(
            encoded_followup, parent, intent, capsule, previous_observed=observed
        )
        == followup
    )

    absent = followup.model_copy(
        update={
            "subtree_result": {"status": "ABSENT", "control_group": intent.expected_control_group}
        }
    )
    assert (
        validate_proven_empty_process_use(
            absent, parent, intent, capsule, previous_observed=observed
        ).subtree_result.status
        == "ABSENT"
    )


def test_proven_empty_event_input_prepares_direct_and_observed_transitions(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    direct_record = _process_use_record(parent)
    direct_evidence = _empty_evidence(intent, capsule)

    direct_event = proven_empty_event_input(
        direct_record, parent, intent, capsule, direct_evidence, NOW + timedelta(seconds=4)
    )
    assert direct_event.process_use_id == intent.process_use_id
    assert direct_event.sequence == 1
    assert direct_event.event_kind == "PROVEN_EMPTY"
    assert (
        decode_proven_empty_process_use(direct_event.event_payload, parent, intent, capsule, None)
        == direct_evidence
    )

    observed = _observation_v2(intent, capsule)
    observed_event_input_value = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=encode_observed_process_use_v2(observed, parent, intent, capsule),
        recorded_at=NOW,
    )
    observed_record = _process_use_record(
        parent, (_stored_process_use_event(observed_event_input_value),)
    )
    followup = _empty_evidence(intent, capsule, previous_observed=observed)
    followup_event = proven_empty_event_input(
        observed_record, parent, intent, capsule, followup, NOW + timedelta(seconds=4)
    )
    assert followup_event.process_use_id == intent.process_use_id
    assert followup_event.sequence == 2
    assert followup_event.event_kind == "PROVEN_EMPTY"
    assert (
        decode_proven_empty_process_use(
            followup_event.event_payload, parent, intent, capsule, observed
        )
        == followup
    )


def test_proven_empty_event_input_rejects_record_parent_and_digest_mismatches(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    record = _process_use_record(parent)
    evidence = _empty_evidence(intent, capsule)

    with pytest.raises(ValueError, match="intent digest"):
        proven_empty_event_input(
            record.model_copy(update={"intent_digest": "0" * 64}),
            parent,
            intent,
            capsule,
            evidence,
            NOW,
        )

    other_intent = _typed_intent_v2(capsule)
    other_parent = _parent_v2(other_intent)
    with pytest.raises(ValueError, match="generic parent"):
        proven_empty_event_input(record, other_parent, other_intent, capsule, evidence, NOW)

    noncanonical_parent = parent.model_copy(update={"intent_payload": parent.intent_payload + b" "})
    noncanonical_record = _process_use_record(noncanonical_parent)
    with pytest.raises(ValueError, match="not canonical"):
        proven_empty_event_input(
            noncanonical_record,
            noncanonical_parent,
            intent,
            capsule,
            evidence,
            NOW,
        )


def test_proven_empty_event_input_rejects_observed_digest_and_canonical_mismatches(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    observed_payload = encode_observed_process_use_v2(observed, parent, intent, capsule)
    event_input = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=observed_payload,
        recorded_at=NOW,
    )
    stored_event = _stored_process_use_event(event_input)
    record = _process_use_record(parent, (stored_event,))
    evidence = _empty_evidence(intent, capsule, previous_observed=observed)

    corrupted_event = stored_event.model_copy(update={"event_digest": "0" * 64})
    with pytest.raises(ValueError, match="event digest"):
        proven_empty_event_input(
            _process_use_record(parent, (corrupted_event,)),
            parent,
            intent,
            capsule,
            evidence,
            NOW,
        )

    noncanonical_payload = observed_payload + b" "
    noncanonical_event = event_input.model_copy(update={"event_payload": noncanonical_payload})
    with pytest.raises(ValueError, match="not canonical"):
        proven_empty_event_input(
            _process_use_record(parent, (_stored_process_use_event(noncanonical_event),)),
            parent,
            intent,
            capsule,
            evidence,
            NOW,
        )

    with pytest.raises(ValueError, match="transition"):
        proven_empty_event_input(
            record, parent, intent, capsule, _empty_evidence(intent, capsule), NOW
        )

    malformed_record = record.model_copy(
        update={"events": (stored_event.model_copy(update={"sequence": 2}),)}
    )
    with pytest.raises(ValueError, match="process-use record is invalid"):
        proven_empty_event_input(malformed_record, parent, intent, capsule, evidence, NOW)


def test_proven_empty_event_input_rejects_terminal_or_unsupported_history(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    direct = _empty_evidence(intent, capsule)
    direct_payload = encode_proven_empty_process_use(direct, parent, intent, capsule, None)
    terminal_direct = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="PROVEN_EMPTY",
        event_payload=direct_payload,
        recorded_at=NOW + timedelta(seconds=4),
    )
    with pytest.raises(ValueError, match="terminal or unsupported"):
        proven_empty_event_input(
            _process_use_record(parent, (_stored_process_use_event(terminal_direct),)),
            parent,
            intent,
            capsule,
            direct,
            NOW + timedelta(seconds=5),
        )

    observed = _observation_v2(intent, capsule)
    observed_input_value = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=encode_observed_process_use_v2(observed, parent, intent, capsule),
        recorded_at=NOW,
    )
    observed_record = _process_use_record(
        parent, (_stored_process_use_event(observed_input_value),)
    )
    followup = _empty_evidence(intent, capsule, previous_observed=observed)
    terminal_followup = proven_empty_event_input(
        observed_record, parent, intent, capsule, followup, NOW + timedelta(seconds=4)
    )
    terminal_record = _process_use_record(
        parent,
        (
            _stored_process_use_event(observed_input_value),
            _stored_process_use_event(terminal_followup),
        ),
    )
    with pytest.raises(ValueError, match="terminal or unsupported"):
        proven_empty_event_input(
            terminal_record, parent, intent, capsule, followup, NOW + timedelta(seconds=5)
        )

    retrograde_terminal = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=2,
        event_kind="PROVEN_EMPTY",
        event_payload=encode_proven_empty_process_use(
            followup, parent, intent, capsule, previous_observed=observed
        ),
        recorded_at=NOW + timedelta(seconds=4),
    )
    retrograde_record = _process_use_record(
        parent,
        (
            _stored_process_use_event(
                observed_input_value.model_copy(update={"recorded_at": NOW + timedelta(seconds=5)})
            ),
            _stored_process_use_event(retrograde_terminal),
        ),
    )
    with pytest.raises(ValueError, match="timestamps are not chronological"):
        proven_empty_event_input(
            retrograde_record, parent, intent, capsule, followup, NOW + timedelta(seconds=7)
        )

    legacy_root = tmp_path / "legacy"
    legacy_root.mkdir()
    legacy_capsule = _make_capsule(legacy_root)
    legacy_intent = _typed_intent(legacy_capsule)
    legacy_parent = _parent(legacy_intent)
    legacy_observed_payload = encode_observed_process_use(
        _observation(legacy_intent, legacy_capsule),
        legacy_parent,
        legacy_intent,
        legacy_capsule,
    )
    legacy_event_input = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=legacy_observed_payload,
        recorded_at=NOW,
    )
    with pytest.raises(ValueError, match="OBSERVED V2 payload is invalid"):
        proven_empty_event_input(
            _process_use_record(parent, (_stored_process_use_event(legacy_event_input),)),
            parent,
            intent,
            capsule,
            followup,
            NOW,
        )


def test_proven_empty_event_input_enforces_event_and_evidence_time_order(
    tmp_path: Path,
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    direct = _empty_evidence(intent, capsule)
    record = _process_use_record(parent)

    with pytest.raises(ValueError, match="recorded before its evidence"):
        proven_empty_event_input(
            record, parent, intent, capsule, direct, NOW + timedelta(seconds=2)
        )

    observed = _observation_v2(intent, capsule)
    observed_input_value = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="OBSERVED",
        event_payload=encode_observed_process_use_v2(observed, parent, intent, capsule),
        recorded_at=NOW + timedelta(seconds=5),
    )
    observed_record = _process_use_record(
        parent, (_stored_process_use_event(observed_input_value),)
    )
    followup = _empty_evidence(intent, capsule, previous_observed=observed)
    with pytest.raises(ValueError, match="precedes its retained predecessor"):
        proven_empty_event_input(
            observed_record,
            parent,
            intent,
            capsule,
            followup,
            NOW + timedelta(seconds=4),
        )


def test_proven_empty_rejects_active_exact_unit_observation(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    active = UnitPresentActiveObservation.model_validate(
        {
            "status": "PRESENT_ACTIVE",
            "unit_id": intent.unit_name,
            "unit_name": intent.unit_name,
            "description": expected_unit_description(
                intent.process_use_id, intent.launch_token, intent.capsule_digest
            ),
            "slice": "codex.slice",
            "invocation_id": "0123456789abcdef0123456789abcdef",
            "load_state": "loaded",
            "active_state": "active",
            "sub_state": "running",
            "job_id": 0,
            "job_path": "/",
            "control_group": intent.expected_control_group,
            "observed_at": NOW,
        }
    )
    invalid_evidence = _empty_evidence(intent, capsule).model_copy(
        update={"unit_observation_before": active}
    )

    with pytest.raises(ValueError, match="active unit observations"):
        validate_proven_empty_process_use(invalid_evidence, parent, intent, capsule, None)


@pytest.mark.parametrize("field", ["unit_observation_before", "unit_observation_after"])
def test_proven_empty_model_rejects_active_observation_directly(tmp_path: Path, field: str) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    active = UnitPresentActiveObservation.model_validate(
        {
            "status": "PRESENT_ACTIVE",
            "unit_id": intent.unit_name,
            "unit_name": intent.unit_name,
            "description": expected_unit_description(
                intent.process_use_id, intent.launch_token, intent.capsule_digest
            ),
            "slice": "codex.slice",
            "invocation_id": "0123456789abcdef0123456789abcdef",
            "load_state": "loaded",
            "active_state": "active",
            "sub_state": "running",
            "job_id": 0,
            "job_path": "/",
            "control_group": intent.expected_control_group,
            "observed_at": NOW + timedelta(seconds=3) if field == "unit_observation_after" else NOW,
        }
    )
    data = _empty_evidence(intent, capsule).model_dump(mode="python")
    data[field] = active

    with pytest.raises(ValidationError, match="active unit observations"):
        CodexProvenEmptyProcessUseV2.model_validate(data)


@pytest.mark.parametrize(
    "payload_mutation",
    [
        lambda payload: payload[:-1] + b',"unit_name":"duplicate"}',
        lambda payload: b" " + payload,
        lambda payload: json.dumps(
            {**json.loads(payload), "unsupported": "field"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii"),
    ],
)
def test_proven_empty_decode_rejects_duplicate_noncanonical_and_unknown_fields(
    tmp_path: Path, payload_mutation: Any
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    encoded = encode_proven_empty_process_use(
        _empty_evidence(intent, capsule), parent, intent, capsule, None
    )
    with pytest.raises(ValueError):
        decode_proven_empty_process_use(payload_mutation(encoded), parent, intent, capsule, None)


def test_observed_v2_rejects_wrong_slice_or_expected_control_group(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    for update in (
        {"unit_slice": "other.slice"},
        {"expected_control_group": "/wrong/codex.slice/unit.scope"},
        {"control_group": "/user.slice/other.scope"},
        {"control_group": ""},
    ):
        with pytest.raises(ValueError):
            validate_observed_process_use_v2(
                observed.model_copy(update=update), parent, intent, capsule
            )


@pytest.mark.parametrize(
    "field,value",
    [
        ("manager_control_group", "/wrong/user.slice"),
        ("user_service_control_group", "/wrong/user.slice"),
        ("proc_main_pid_cgroup", "/wrong/init.scope"),
        ("user_service_unit_name", "user@wrong.service"),
        ("expected_control_group", "/wrong/codex.slice/unit.scope"),
        ("expected_control_group", ""),
        ("unit_slice", "wrong.slice"),
        (
            "observer_cgroup_namespace",
            NamespaceDeviceInode(device=4, inode=4026531900),
        ),
        ("pinned_cgroup_root_identity", "wrong-pinned-root"),
        ("cgroup2_mount_root", "/sys/fs/cgroup"),
        ("main_pid_after", 4321),
        ("main_pid_start_time_after", 11111),
    ],
)
def test_proven_empty_rejects_locator_namespace_mount_and_pid_mismatches(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    proof = _empty_evidence(intent, capsule)
    with pytest.raises((ValueError, ValidationError)):
        validate_proven_empty_process_use(
            proof.model_copy(update={field: value}), parent, intent, capsule, None
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("load_state", "loaded"),
        ("unit_name", "other.scope"),
    ],
)
def test_proven_empty_requires_exact_unit_observation_brackets(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    proof = _empty_evidence(intent, capsule)
    before = proof.unit_observation_before.model_copy(update={field: value})
    with pytest.raises((ValueError, ValidationError)):
        validate_proven_empty_process_use(
            proof.model_copy(update={"unit_observation_before": before}),
            parent,
            intent,
            capsule,
            None,
        )

    late_before = proof.unit_observation_before.model_copy(
        update={"observed_at": proof.filesystem_check_completed_at + timedelta(seconds=1)}
    )
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(
            proof.model_copy(update={"unit_observation_before": late_before}),
            parent,
            intent,
            capsule,
            None,
        )


def test_proven_empty_accepts_retained_present_stopped_unit_and_garbage_collection(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    before = _present_unit_observation(intent, NOW)
    after = _present_unit_observation(intent, NOW + timedelta(seconds=3))
    present = _empty_evidence(
        intent,
        capsule,
        unit_observation_before=before,
        unit_observation_after=after,
    )
    assert validate_proven_empty_process_use(present, parent, intent, capsule, None) == present
    assert (
        decode_proven_empty_process_use(
            encode_proven_empty_process_use(present, parent, intent, capsule, None),
            parent,
            intent,
            capsule,
            None,
        )
        == present
    )

    failed_before = _present_unit_observation(
        intent, NOW, active_state="failed", sub_state="failed"
    )
    failed_after = failed_before.model_copy(update={"observed_at": NOW + timedelta(seconds=3)})
    failed_terminal = _empty_evidence(
        intent,
        capsule,
        unit_observation_before=failed_before,
        unit_observation_after=failed_after,
    )
    assert (
        validate_proven_empty_process_use(failed_terminal, parent, intent, capsule, None)
        == failed_terminal
    )

    after_gc = _empty_evidence(
        intent,
        capsule,
        previous_observed=observed,
        unit_observation_before=before,
        unit_observation_after=UnitAbsentObservation(
            status="ABSENT",
            unit_name=intent.unit_name,
            load_state="not-found",
            observed_at=NOW + timedelta(seconds=3),
        ),
    )
    assert (
        validate_proven_empty_process_use(after_gc, parent, intent, capsule, observed) == after_gc
    )
    assert (
        decode_proven_empty_process_use(
            encode_proven_empty_process_use(after_gc, parent, intent, capsule, observed),
            parent,
            intent,
            capsule,
            observed,
        )
        == after_gc
    )
    assert isinstance(after_gc.unit_observation_before, UnitPresentStoppedObservation)
    assert after_gc.unit_observation_before.invocation_id == observed.invocation_id


def test_proven_empty_accepts_pruned_control_group_only_with_absent_subtree(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    exact = _present_unit_observation(intent, NOW)
    pruned = _pruned_unit_observation(intent, NOW + timedelta(seconds=3))
    absent_subtree = {"status": "ABSENT", "control_group": intent.expected_control_group}

    exact_to_pruned = _empty_evidence(
        intent,
        capsule,
        previous_observed=observed,
        unit_observation_before=exact,
        unit_observation_after=pruned,
        subtree_result=absent_subtree,
    )
    assert (
        validate_proven_empty_process_use(exact_to_pruned, parent, intent, capsule, observed)
        == exact_to_pruned
    )
    assert (
        decode_proven_empty_process_use(
            encode_proven_empty_process_use(exact_to_pruned, parent, intent, capsule, observed),
            parent,
            intent,
            capsule,
            observed,
        )
        == exact_to_pruned
    )

    pruned_to_pruned = _empty_evidence(
        intent,
        capsule,
        unit_observation_before=pruned.model_copy(update={"observed_at": NOW}),
        unit_observation_after=pruned,
        subtree_result=absent_subtree,
    )
    assert (
        validate_proven_empty_process_use(pruned_to_pruned, parent, intent, capsule, None)
        == pruned_to_pruned
    )


def test_proven_empty_rejects_pruned_control_group_reappearance_or_population(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    exact = _present_unit_observation(intent, NOW + timedelta(seconds=3))
    pruned = _pruned_unit_observation(intent, NOW)
    with pytest.raises(ValueError):
        _empty_evidence(
            intent,
            capsule,
            unit_observation_before=pruned,
            unit_observation_after=exact,
            subtree_result={
                "status": "ABSENT",
                "control_group": intent.expected_control_group,
            },
        )

    with pytest.raises(ValueError):
        _empty_evidence(
            intent,
            capsule,
            unit_observation_before=pruned,
            unit_observation_after=UnitAbsentObservation(
                status="ABSENT",
                unit_name=intent.unit_name,
                load_state="not-found",
                observed_at=NOW + timedelta(seconds=3),
            ),
        )

    pruned_after = pruned.model_copy(update={"observed_at": NOW + timedelta(seconds=3)})
    for before, after in (
        (exact.model_copy(update={"observed_at": NOW}), pruned_after),
        (pruned, pruned_after),
    ):
        valid_absent = _empty_evidence(
            intent,
            capsule,
            unit_observation_before=before,
            unit_observation_after=after,
            subtree_result={
                "status": "ABSENT",
                "control_group": intent.expected_control_group,
            },
        )
        populated = valid_absent.model_copy(
            update={
                "subtree_result": CgroupSubtreePopulatedEmpty(
                    status="POPULATED",
                    control_group=intent.expected_control_group,
                    populated=0,
                )
            }
        )
        with pytest.raises(ValueError):
            validate_proven_empty_process_use(populated, parent, intent, capsule, None)

    wrong_subtree = valid_absent.model_copy(
        update={
            "subtree_result": {
                "status": "ABSENT",
                "control_group": "/user.slice/wrong.scope",
            }
        }
    )
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(wrong_subtree, parent, intent, capsule, None)


@pytest.mark.parametrize(
    "field,value",
    [
        ("device", 999),
        ("inode", 999),
        ("owner_uid", 999),
        ("mode", 0o701),
        ("path", "/different/cgroup/root"),
    ],
)
def test_proven_empty_requires_both_manager_root_identities_to_match_intent(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    proof = _empty_evidence(intent, capsule)
    changed_identity = intent.manager_control_group_root_identity.model_copy(update={field: value})
    changed_both = proof.model_copy(
        update={
            "manager_control_group_root_identity_before": changed_identity,
            "manager_control_group_root_identity_after": changed_identity,
        }
    )
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(changed_both, parent, intent, capsule, None)

    changed_before_only = proof.model_copy(
        update={"manager_control_group_root_identity_before": changed_identity}
    )
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(changed_before_only, parent, intent, capsule, None)


def test_proven_empty_rejects_unit_reappearance_replacement_and_observed_mismatch(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    absent = _empty_evidence(intent, capsule)
    appearing = absent.model_copy(
        update={
            "unit_observation_after": _present_unit_observation(intent, NOW + timedelta(seconds=3))
        }
    )
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(appearing, parent, intent, capsule, None)

    before = _present_unit_observation(intent, NOW)
    replaced = _present_unit_observation(intent, NOW + timedelta(seconds=3), invocation_id="f" * 32)
    stable_proof = _empty_evidence(
        intent,
        capsule,
        unit_observation_before=before,
        unit_observation_after=before.model_copy(
            update={"observed_at": NOW + timedelta(seconds=3)}
        ),
    )
    changed = stable_proof.model_copy(update={"unit_observation_after": replaced})
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(changed, parent, intent, capsule, None)

    mismatched_proof = _empty_evidence(
        intent,
        capsule,
        previous_observed=observed,
        unit_observation_before=before,
        unit_observation_after=before.model_copy(
            update={"observed_at": NOW + timedelta(seconds=3)}
        ),
    )
    mismatched_observed = mismatched_proof.model_copy(
        update={
            "unit_observation_before": replaced.model_copy(update={"observed_at": NOW}),
            "unit_observation_after": replaced.model_copy(
                update={"observed_at": NOW + timedelta(seconds=3)}
            ),
        }
    )
    with pytest.raises(ValueError, match="retained OBSERVED identity"):
        validate_proven_empty_process_use(mismatched_observed, parent, intent, capsule, observed)


@pytest.mark.parametrize(
    "updates",
    [
        {"description": "wrong"},
        {"slice": "other.slice"},
        {"control_group": "/user.slice/other.scope"},
        {"active_state": "active"},
        {"sub_state": "running"},
        {"active_state": "inactive", "sub_state": "failed"},
        {"job_id": 1},
        {"job_path": "/org/freedesktop/systemd1/job/1"},
        {"unit_id": "other.scope"},
        {"unit_id": "other.scope", "unit_name": "other.scope"},
        {"invocation_id": "not-an-invocation-id"},
        {"invocation_id": "0" * 32},
        {"control_group": ""},
    ],
)
def test_proven_empty_rejects_unverified_present_unit_snapshot(
    tmp_path: Path, updates: dict[str, object]
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    present = _present_unit_observation(intent, NOW)
    bad = present.model_copy(update=updates)
    proof = _empty_evidence(
        intent,
        capsule,
        unit_observation_before=present,
        unit_observation_after=present.model_copy(
            update={"observed_at": NOW + timedelta(seconds=3)}
        ),
    )
    copied = proof.model_copy(
        update={
            "unit_observation_before": bad,
            "unit_observation_after": bad.model_copy(
                update={"observed_at": NOW + timedelta(seconds=3)}
            ),
        }
    )
    with pytest.raises((ValueError, ValidationError)):
        validate_proven_empty_process_use(copied, parent, intent, capsule, None)


def test_proven_empty_requires_zero_population_and_matching_previous_observation(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    proof = _empty_evidence(intent, capsule, previous_observed=observed)

    populated = proof.subtree_result.model_copy(update={"populated": 1})
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(
            proof.model_copy(update={"subtree_result": populated}),
            parent,
            intent,
            capsule,
            previous_observed=observed,
        )
    with pytest.raises(ValueError, match="retained OBSERVED identity"):
        validate_proven_empty_process_use(
            proof.model_copy(update={"previous_observed_invocation_id": "f" * 32}),
            parent,
            intent,
            capsule,
            previous_observed=observed,
        )
    with pytest.raises(ValueError, match="retained OBSERVED identity"):
        validate_proven_empty_process_use(
            proof.model_copy(update={"previous_observed_control_group": "/user.slice/other.scope"}),
            parent,
            intent,
            capsule,
            previous_observed=observed,
        )
    with pytest.raises(ValueError, match="transition"):
        validate_proven_empty_process_use(proof, parent, intent, capsule, None)


@pytest.mark.parametrize("population", [False, 0.0])
def test_proven_empty_rejects_coerced_nested_population_on_validate_and_encode(
    tmp_path: Path, population: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    proof = _empty_evidence(intent, capsule)
    copied_subtree = proof.subtree_result.model_copy(update={"populated": population})
    copied_proof = proof.model_copy(update={"subtree_result": copied_subtree})
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(copied_proof, parent, intent, capsule, None)
    with pytest.raises(ValueError):
        encode_proven_empty_process_use(copied_proof, parent, intent, capsule, None)


@pytest.mark.parametrize("population", [False, 0.0])
def test_populated_empty_model_rejects_non_integer_zero_at_construction(
    tmp_path: Path, population: object
) -> None:
    intent = _typed_intent_v2(_make_capsule(tmp_path))
    with pytest.raises(ValidationError):
        CgroupSubtreePopulatedEmpty(
            status="POPULATED",
            control_group=intent.expected_control_group,
            populated=cast(Any, population),
        )
    with pytest.raises(ValidationError):
        CgroupSubtreePopulatedEmpty.model_validate(
            {
                "status": "POPULATED",
                "control_group": intent.expected_control_group,
                "populated": population,
            }
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("payload_version", False),
        ("payload_version", 2.0),
        ("resolver_version", True),
        ("resolver_version", 1.0),
    ],
)
def test_v2_intent_version_fields_reject_bool_and_float_copies(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    copied = intent.model_copy(update={field: value})
    with pytest.raises(ValueError):
        validate_process_use_intent(copied, parent, capsule)
    with pytest.raises(ValueError):
        encode_process_use_intent_v2(copied, parent, capsule)


@pytest.mark.parametrize("value", [False, 2.0])
def test_v2_observed_payload_version_rejects_bool_and_float_copies(
    tmp_path: Path, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observation = _observation_v2(intent, capsule).model_copy(update={"payload_version": value})
    with pytest.raises(ValueError):
        validate_observed_process_use_v2(observation, parent, intent, capsule)
    with pytest.raises(ValueError):
        encode_observed_process_use_v2(observation, parent, intent, capsule)


def test_v2_observed_rejects_zero_invocation_id_but_v1_audit_decode_is_unchanged(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    v1_intent = _typed_intent(capsule)
    v1_parent = _parent(v1_intent)
    v1_observation = _observation(v1_intent, capsule).model_copy(update={"invocation_id": "0" * 32})
    v1_bytes = encode_observed_process_use(v1_observation, v1_parent, v1_intent, capsule)
    assert decode_observed_process_use(v1_bytes, v1_parent, v1_intent, capsule) == v1_observation

    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observation = _observation_v2(intent, capsule).model_copy(update={"invocation_id": "0" * 32})
    with pytest.raises(ValueError):
        validate_observed_process_use_v2(observation, parent, intent, capsule)
    with pytest.raises(ValueError):
        encode_observed_process_use_v2(observation, parent, intent, capsule)


@pytest.mark.parametrize(
    "field,value",
    [
        ("evidence_version", False),
        ("evidence_version", 1.0),
        ("intent_payload_version", True),
        ("intent_payload_version", 2.0),
        ("resolver_version", False),
        ("resolver_version", 1.0),
    ],
)
def test_proven_empty_version_fields_reject_bool_and_float_copies(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    copied = _empty_evidence(intent, capsule).model_copy(update={field: value})
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(copied, parent, intent, capsule, None)
    with pytest.raises(ValueError):
        encode_proven_empty_process_use(copied, parent, intent, capsule, None)


def test_proven_empty_transition_requires_matching_history_argument(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    observed = _observation_v2(intent, capsule)
    direct = _empty_evidence(intent, capsule)
    with pytest.raises(ValueError, match="transition"):
        validate_proven_empty_process_use(direct, parent, intent, capsule, observed)
    observed_proof = _empty_evidence(intent, capsule, previous_observed=observed)
    with pytest.raises(ValueError):
        validate_proven_empty_process_use(
            observed_proof.model_copy(update={"transition": "INTENT_TO_PROVEN_EMPTY"}),
            parent,
            intent,
            capsule,
            observed,
        )
    with pytest.raises(ValueError, match="transition"):
        validate_proven_empty_process_use(observed_proof, parent, intent, capsule, None)


def test_v1_intent_cannot_authorize_proven_empty_or_gain_a_locator(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    v1 = _typed_intent(capsule)
    parent = _parent(v1)
    with pytest.raises((TypeError, ValueError)):
        validate_process_use_intent(cast(Any, v1), parent, capsule)
    with pytest.raises((TypeError, ValueError)):
        validate_proven_empty_process_use(
            cast(Any, _empty_evidence(_typed_intent_v2(capsule), capsule)),
            parent,
            cast(Any, v1),
            capsule,
            None,
        )


@pytest.mark.parametrize(
    "payload_mutation",
    [
        lambda payload: payload[:-1] + b',"process_use_id":"duplicate"}',
        lambda payload: b" " + payload,
        lambda payload: json.dumps(
            {**json.loads(payload), "extra": "field"}, sort_keys=True, separators=(",", ":")
        ).encode("ascii"),
        lambda payload: payload.replace(b"agent.scope", b"agent.scope\xc3\xa9"),
        lambda payload: b"x" * (1024 * 1024 + 1),
        lambda payload: b'{"nested":' + b"[" * 20000 + b"0" + b"]" * 20000 + b"}",
    ],
)
def test_observed_decode_rejects_duplicate_noncanonical_nonascii_and_unbounded_bytes(
    tmp_path: Path, payload_mutation: Any
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    observation = _observation(intent, capsule)
    encoded = encode_observed_process_use(observation, parent, intent, capsule)
    with pytest.raises(ValueError):
        decode_observed_process_use(payload_mutation(encoded), parent, intent, capsule)


def test_quota_intent_is_discriminated_and_carries_no_task_key(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    base = _typed_intent(capsule)
    data = base.model_dump(mode="python")
    data.pop("invocation_key")
    data["purpose"] = "QUOTA_OBSERVATION"
    data["quota_observation_id"] = "quota.observation.one"
    quota = QuotaObservationProcessUseIntent.model_validate(data)
    parent = _parent(quota)
    encoded = encode_process_use_intent(quota, parent, capsule)
    assert decode_process_use_intent(encoded, parent, capsule) == quota
    with pytest.raises(ValidationError):
        QuotaObservationProcessUseIntent.model_validate(
            {**quota.model_dump(mode="python"), "invocation_key": base.invocation_key}
        )
    with pytest.raises(ValidationError, match="must differ"):
        QuotaObservationProcessUseIntent.model_validate(
            {**quota.model_dump(mode="python"), "quota_observation_id": quota.process_use_id}
        )


@pytest.mark.parametrize(
    "payload",
    [
        b'{"purpose":"TASK_ATTEMPT","purpose":"QUOTA_OBSERVATION"}',
        b"{",
        b'{ "purpose":"TASK_ATTEMPT"}',
        b'{"purpose":"TASK_ATTEMPT","extra":"value"}',
        b'{"purpose":"TASK_ATTEMPT"}\xff',
        b"x" * (1024 * 1024 + 1),
        b'{"nested":' + b"[" * 20000 + b"0" + b"]" * 20000 + b"}",
    ],
)
def test_intent_decode_rejects_malformed_noncanonical_and_unbounded_bytes(
    tmp_path: Path, payload: bytes
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    with pytest.raises(ValueError):
        decode_process_use_intent(payload, parent, capsule)


@pytest.mark.parametrize(
    "field,value",
    [
        ("process_use_id", "codex.process-use.p00000000000000000000000000000000"),
        ("runtime_id", "runtime.other"),
        ("owner_generation", 99),
        ("capsule_digest", "0" * 64),
        ("provider_id", "provider.other"),
        ("profile_id", "profile.other"),
        ("unit_name", "agent-harness-alpha-unrelated.scope"),
    ],
)
def test_typed_intent_rejects_wrong_generic_parent_bindings(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    with pytest.raises(ValueError):
        validate_unbound_process_use_intent_v1(
            intent, parent.model_copy(update={field: value}), capsule
        )


def test_intent_rejects_parent_payload_and_capsule_reference_mismatches(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    with pytest.raises(ValueError):
        canonical_process_use_intent_bytes(
            intent.model_copy(update={"unexpected": "discarded-by-model-dump"})
        )
    with pytest.raises(ValueError):
        validate_unbound_process_use_intent_v1(
            intent,
            parent.model_copy(update={"unexpected": "parent-extra"}),
            capsule,
        )
    with pytest.raises(ValueError):
        validate_unbound_process_use_intent_v1(
            intent,
            parent,
            capsule.model_copy(update={"unexpected": "capsule-extra"}),
        )
    profile = capsule.profiles[0].model_copy(update={"unexpected": "nested-extra"})
    with pytest.raises(ValueError):
        validate_unbound_process_use_intent_v1(
            intent,
            parent,
            capsule.model_copy(update={"profiles": (profile,)}),
        )
    with pytest.raises(ValueError, match="generic parent payload"):
        validate_unbound_process_use_intent_v1(
            intent, parent.model_copy(update={"intent_payload": b"{}"}), capsule
        )

    other_generation = capsule.model_copy(update={"candidate_generation": 4})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_unbound_process_use_intent_v1(intent, parent, other_generation)

    with pytest.raises(ValueError, match="typed Codex process-use intent"):
        validate_unbound_process_use_intent_v1(
            intent.model_copy(update={"launch_token": "p" + "1" * 32}), parent, capsule
        )
    with pytest.raises(ValueError, match="typed Codex process-use intent"):
        validate_unbound_process_use_intent_v1(
            intent.model_copy(update={"unit_name": "agent-harness-alpha-wrong.scope"}),
            parent,
            capsule,
        )

    wrong_typed_digest = intent.model_copy(update={"capsule_digest": "0" * 64})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_unbound_process_use_intent_v1(
            wrong_typed_digest, _parent(wrong_typed_digest), capsule
        )

    other_runtime = capsule.model_copy(update={"runtime_id": "runtime.other"})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_unbound_process_use_intent_v1(intent, parent, other_runtime)

    missing_membership = capsule.model_copy(
        update={"project_profiles": (("project.other", "alpha"),)}
    )
    missing_membership_intent = intent.model_copy(
        update={"capsule_digest": capsule_sha256(missing_membership)}
    )
    with pytest.raises(ValueError, match="Project/profile"):
        validate_unbound_process_use_intent_v1(
            missing_membership_intent,
            _parent(missing_membership_intent),
            missing_membership,
        )


@pytest.mark.parametrize(
    "field", ("profile_root", "profile_lock", "manager_namespace", "expected_executables")
)
def test_intent_rejects_wrong_capsule_identity_references(tmp_path: Path, field: str) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    update: dict[str, Any]
    if field == "profile_root":
        update = {field: intent.profile_lock}
    elif field == "profile_lock":
        update = {field: intent.profile_root}
    elif field == "manager_namespace":
        update = {
            field: intent.manager_namespace.model_copy(
                update={"runtime_uid": intent.manager_namespace.runtime_uid + 1}
            )
        }
    else:
        update = {field: tuple(reversed(intent.expected_executables))}
    with pytest.raises(ValueError, match="identity differs"):
        validate_unbound_process_use_intent_v1(intent.model_copy(update=update), parent, capsule)


def test_task_intent_rejects_unselected_profile_and_quota_cross_lane_field(
    tmp_path: Path,
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    quota_field = {**intent.model_dump(mode="python"), "quota_observation_id": "quota.one"}
    with pytest.raises(ValidationError):
        TaskAttemptProcessUseIntent.model_validate(quota_field)

    unselected = intent.model_copy(
        update={
            "profile_id": "profile.other",
            "unit_name": "agent-harness-profile.other-" + intent.launch_token + ".scope",
        }
    )
    with pytest.raises(ValueError, match="profile is not selected"):
        validate_unbound_process_use_intent_v1(unselected, _parent(unselected), capsule)


@pytest.mark.parametrize(
    "field,value",
    [
        ("process_use_id", "codex.process-use.p" + "1" * 32),
        ("runtime_id", "runtime.other"),
        ("owner_generation", 9),
        ("capsule_digest", "0" * 64),
        ("provider_id", "provider.other"),
        ("profile_id", "profile.other"),
        ("unit_name", "agent-harness-alpha-other.scope"),
        ("manager_namespace", "wrong-manager"),
        ("unit_description", "agent-harness-process-use=other;token=other;capsule=" + "0" * 64),
        ("invocation_id", "not-an-invocation-id"),
        ("control_group", "relative/path"),
        ("control_group", "//user.slice/unit.scope"),
        ("control_group", "/user.slice/./unit.scope"),
    ],
)
def test_observed_payload_rejects_identity_description_and_observation_mismatches(
    tmp_path: Path, field: str, value: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    observation = _observation(intent, capsule)
    if field == "manager_namespace":
        value = observation.manager_namespace.model_copy(
            update={"runtime_uid": observation.manager_namespace.runtime_uid + 1}
        )
    with pytest.raises((ValueError, ValidationError)):
        validate_observed_process_use(
            observation.model_copy(update={field: value}), parent, intent, capsule
        )


def test_observed_encoder_rejects_copied_extra_fields(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    observation = _observation(intent, capsule)
    with pytest.raises(ValueError):
        encode_observed_process_use(
            observation.model_copy(update={"unexpected": "observation-extra"}),
            parent,
            intent,
            capsule,
        )


def test_unit_identity_uses_random_token_and_existing_launch_naming_contract() -> None:
    first = new_process_use_unit_identity("alpha")
    second = new_process_use_unit_identity("alpha")
    assert first != second
    assert len(first.launch_token) == 33
    assert len(bytes.fromhex(first.launch_token[1:])) == 16
    assert first.process_use_id.endswith(first.launch_token)
    assert first.unit_name == f"agent-harness-alpha-{first.launch_token}.scope"
    assert second.process_use_id.endswith(second.launch_token)
    assert second.unit_name == f"agent-harness-alpha-{second.launch_token}.scope"


GOLDEN_V1_PATH = Path(__file__).with_name("golden_proven_empty_v1.json")
GOLDEN_V1_SHA256 = "d71048b93ecb7ab809d9e3570b3a135ce4f438c33787b7902b5831ccf90f316a"


def test_golden_v1_payload_decodes_byte_identically_and_is_never_accepted_as_v2() -> None:
    from agent_harness.providers.codex.process_use import (
        _PROVEN_EMPTY_V1_ADAPTER,
        _PROVEN_EMPTY_V2_ADAPTER,
        _decode_proven_empty_evidence,
        _encode_model,
    )

    golden = GOLDEN_V1_PATH.read_bytes().rstrip(b"\n")
    assert hashlib.sha256(golden).hexdigest() == GOLDEN_V1_SHA256
    decoded = json.loads(golden)
    assert decoded["evidence_version"] == 1
    v1 = _PROVEN_EMPTY_V1_ADAPTER.validate_python(decoded)
    assert type(v1) is CodexProvenEmptyProcessUse
    assert _encode_model(v1) == golden
    assert type(_decode_proven_empty_evidence(decoded)) is CodexProvenEmptyProcessUse
    with pytest.raises(ValidationError):
        _PROVEN_EMPTY_V2_ADAPTER.validate_python(decoded)
    upgraded = {**decoded, "evidence_version": 2}
    with pytest.raises(ValidationError):
        _PROVEN_EMPTY_V2_ADAPTER.validate_python(upgraded)
    with pytest.raises(ValidationError):
        _PROVEN_EMPTY_V1_ADAPTER.validate_python({**decoded, "evidence_version": 2})


def test_v2_evidence_round_trips_and_is_distinct_from_v1(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    v2 = _empty_evidence(intent, capsule)
    assert type(v2) is CodexProvenEmptyProcessUseV2
    assert v2.evidence_version == 2 and v2.attestation_version == 1
    assert v2.manager_peer_binding == "NONE"
    for forbidden in ("manager_cgroup_namespace", "manager_mount_namespace"):
        assert forbidden not in type(v2).model_fields
    encoded = encode_proven_empty_process_use(v2, parent, intent, capsule, None)
    decoded = decode_proven_empty_process_use(encoded, parent, intent, capsule, None)
    assert type(decoded) is CodexProvenEmptyProcessUseV2
    assert json.loads(encoded)["evidence_version"] == 2


def test_v1_evidence_is_read_only_and_never_written(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    v1 = _empty_evidence_v1(intent, capsule)
    with pytest.raises(TypeError, match="exactly CodexProvenEmptyProcessUseV2"):
        encode_proven_empty_process_use(cast(Any, v1), parent, intent, capsule, None)
    with pytest.raises(TypeError, match="exactly CodexProvenEmptyProcessUseV2"):
        proven_empty_event_input(
            _process_use_record(parent), parent, intent, capsule, cast(Any, v1), NOW
        )
    # V1 still validates, and its canonical bytes still decode as V1, for reading history only.
    assert validate_proven_empty_process_use(v1, parent, intent, capsule, None) == v1
    from agent_harness.providers.codex.process_use import _encode_model

    stored = _encode_model(v1)
    decoded = decode_proven_empty_process_use(stored, parent, intent, capsule, None)
    assert type(decoded) is CodexProvenEmptyProcessUse
    assert _encode_model(decoded) == stored


def test_v1_and_v2_field_sets_cannot_be_mixed(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    v2_data = _empty_evidence(intent, capsule).model_dump(mode="python")
    v1_data = _empty_evidence_v1(intent, capsule).model_dump(mode="python")
    with pytest.raises(ValidationError):
        CodexProvenEmptyProcessUseV2.model_validate(
            {**v2_data, "manager_cgroup_namespace": v1_data["manager_cgroup_namespace"]}
        )
    with pytest.raises(ValidationError):
        CodexProvenEmptyProcessUse.model_validate(
            {**v1_data, "mount_id_set_sha256": v2_data["mount_id_set_sha256"]}
        )
    with pytest.raises(ValidationError):
        CodexProvenEmptyProcessUseV2.model_validate({**v2_data, "evidence_version": 1})
    with pytest.raises(ValidationError):
        CodexProvenEmptyProcessUse.model_validate({**v1_data, "evidence_version": 2})


@pytest.mark.parametrize("version", [0, 3, "2", True, 2.0, None, "v2"])
def test_decode_rejects_unknown_or_coerced_evidence_versions(
    tmp_path: Path, version: object
) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    payload = json.loads(
        encode_proven_empty_process_use(
            _empty_evidence(intent, capsule), parent, intent, capsule, None
        )
    )
    payload["evidence_version"] = version
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
    with pytest.raises(ValueError):
        decode_proven_empty_process_use(encoded, parent, intent, capsule, None)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("observer_cgroup_namespace", NamespaceDeviceInode(device=4, inode=4026531900)),
        ("user_manager_init_scope_control_group", "/wrong/init.scope"),
        ("attested_cgroup2_mount_id", 73),
        ("mountinfo_attempts", 4),
        ("mountinfo_attempts", 0),
        ("manager_peer_binding", "SO_PEERPIDFD"),
        ("mount_id_set_sha256", "xyz"),
        ("mount_count", 0),
        ("attestation_version", 2),
    ],
)
def test_v2_attestation_fields_are_validated(tmp_path: Path, field: str, value: object) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    data = _empty_evidence(intent, capsule).model_dump(mode="python")
    data[field] = value
    with pytest.raises(ValidationError):
        CodexProvenEmptyProcessUseV2.model_validate(data)


def test_stored_v1_proven_empty_event_is_terminal_history_and_blocks_new_evidence(
    tmp_path: Path,
) -> None:
    from agent_harness.providers.codex.process_use import _encode_model

    capsule = _make_v2_capsule(tmp_path)
    intent = _typed_intent_v2(capsule)
    parent = _parent_v2(intent)
    v1 = _empty_evidence_v1(intent, capsule)
    payload = _encode_model(v1)
    event = ProviderProcessUseEventInput(
        process_use_id=intent.process_use_id,
        sequence=1,
        event_kind="PROVEN_EMPTY",
        event_payload=payload,
        recorded_at=NOW + timedelta(seconds=4),
    )
    record = _process_use_record(parent, (_stored_process_use_event(event),))
    with pytest.raises(ValueError, match="terminal or unsupported"):
        proven_empty_event_input(
            record,
            parent,
            intent,
            capsule,
            _empty_evidence(intent, capsule),
            NOW + timedelta(seconds=9),
        )
    stored = decode_proven_empty_process_use(payload, parent, intent, capsule, None)
    assert type(stored) is CodexProvenEmptyProcessUse
