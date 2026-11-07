"""Offline strict Codex process-use intent and observation payload tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from test_codex_recovery_capsule import _make_capsule

from agent_harness.contracts import RunScope
from agent_harness.providers.codex.process_use import (
    CodexManagerNamespace,
    CodexObservedProcessUse,
    QuotaObservationProcessUseIntent,
    TaskAttemptProcessUseIntent,
    canonical_process_use_intent_bytes,
    decode_observed_process_use,
    decode_process_use_intent,
    encode_observed_process_use,
    encode_process_use_intent,
    expected_unit_description,
    new_process_use_unit_identity,
    observed_event_input,
    validate_observed_process_use,
    validate_process_use_intent,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsule,
    capsule_sha256,
)
from agent_harness.state import ProviderInvocationKey
from agent_harness.state.invocations import ProviderProcessUseIntent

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
        expected_executables=capsule.executables,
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
    intent: TaskAttemptProcessUseIntent | QuotaObservationProcessUseIntent,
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
        validate_process_use_intent(intent, parent.model_copy(update={field: value}), capsule)


def test_intent_rejects_parent_payload_and_capsule_reference_mismatches(tmp_path: Path) -> None:
    capsule = _make_capsule(tmp_path)
    intent = _typed_intent(capsule)
    parent = _parent(intent)
    with pytest.raises(ValueError):
        canonical_process_use_intent_bytes(
            intent.model_copy(update={"unexpected": "discarded-by-model-dump"})
        )
    with pytest.raises(ValueError):
        validate_process_use_intent(
            intent,
            parent.model_copy(update={"unexpected": "parent-extra"}),
            capsule,
        )
    with pytest.raises(ValueError):
        validate_process_use_intent(
            intent,
            parent,
            capsule.model_copy(update={"unexpected": "capsule-extra"}),
        )
    profile = capsule.profiles[0].model_copy(update={"unexpected": "nested-extra"})
    with pytest.raises(ValueError):
        validate_process_use_intent(
            intent,
            parent,
            capsule.model_copy(update={"profiles": (profile,)}),
        )
    with pytest.raises(ValueError, match="generic parent payload"):
        validate_process_use_intent(
            intent, parent.model_copy(update={"intent_payload": b"{}"}), capsule
        )

    other_generation = capsule.model_copy(update={"candidate_generation": 4})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_process_use_intent(intent, parent, other_generation)

    with pytest.raises(ValueError, match="typed Codex process-use intent"):
        validate_process_use_intent(
            intent.model_copy(update={"launch_token": "p" + "1" * 32}), parent, capsule
        )
    with pytest.raises(ValueError, match="typed Codex process-use intent"):
        validate_process_use_intent(
            intent.model_copy(update={"unit_name": "agent-harness-alpha-wrong.scope"}),
            parent,
            capsule,
        )

    wrong_typed_digest = intent.model_copy(update={"capsule_digest": "0" * 64})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_process_use_intent(wrong_typed_digest, _parent(wrong_typed_digest), capsule)

    other_runtime = capsule.model_copy(update={"runtime_id": "runtime.other"})
    with pytest.raises(ValueError, match="recovery capsule"):
        validate_process_use_intent(intent, parent, other_runtime)

    missing_membership = capsule.model_copy(
        update={"project_profiles": (("project.other", "alpha"),)}
    )
    missing_membership_intent = intent.model_copy(
        update={"capsule_digest": capsule_sha256(missing_membership)}
    )
    with pytest.raises(ValueError, match="Project/profile"):
        validate_process_use_intent(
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
        validate_process_use_intent(intent.model_copy(update=update), parent, capsule)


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
        validate_process_use_intent(unselected, _parent(unselected), capsule)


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
