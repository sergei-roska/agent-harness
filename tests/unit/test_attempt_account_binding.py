from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

import agent_harness.contracts.attempt_account_binding as binding_module
from agent_harness.contracts.attempt_account_binding import AttemptAccountBinding
from agent_harness.contracts.execution import AttemptRecord, RunScope
from agent_harness.contracts.providers import ProviderObservationEvidence

NOW = datetime(2026, 11, 10, 12, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64


def codex_evidence(*, observed_at: datetime = NOW) -> ProviderObservationEvidence:
    return ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT",
        reference="codex app-server account/rateLimits/read 0.166.0",
        observed_at=observed_at,
    )


def fixture_evidence(*, observed_at: datetime = NOW) -> ProviderObservationEvidence:
    return ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="runner test observation",
        observed_at=observed_at,
        test_only=True,
    )


def make_binding(**changes: object) -> AttemptAccountBinding:
    values: dict[str, object] = {
        "scope": {"project_id": "project.alpha", "task_id": "task.alpha", "run_id": "run.1"},
        "snapshot_id": "snapshot.1",
        "snapshot_sha256": "c" * 64,
        "step_id": "step.1",
        "attempt_id": "attempt.1",
        "agent_id": "agent.alpha",
        "provider_id": "provider.codex",
        "profile_id": "profile.alpha",
        "profile_revision": 2,
        "catalog_settings_revision": 3,
        "catalog_bucket_kind": "CATALOG_ACCOUNT_HASH",
        "catalog_account_id_sha256": HASH_A,
        "observed_account_id_sha256": HASH_A,
        "identity_status": "MATCHED",
        "observation_evidence": codex_evidence(),
        "bound_at": NOW + timedelta(seconds=1),
    }
    values.update(changes)
    return AttemptAccountBinding.model_validate(values)


@pytest.mark.parametrize(
    ("changes", "expected_bucket", "expected_status"),
    [
        (
            {},
            ("CATALOG_ACCOUNT_HASH", HASH_A),
            "MATCHED",
        ),
        (
            {
                "catalog_account_id_sha256": None,
                "catalog_bucket_kind": "SNAPSHOT_SHARED_QUOTA_ID",
                "shared_quota_id": "quota.shared",
                "observed_account_id_sha256": HASH_B,
                "identity_status": "OBSERVED_ONLY",
            },
            ("SNAPSHOT_SHARED_QUOTA_ID", "quota.shared"),
            "OBSERVED_ONLY",
        ),
        (
            {
                "catalog_account_id_sha256": None,
                "catalog_bucket_kind": "PROFILE_ID_FALLBACK",
                "shared_quota_id": None,
                "observed_account_id_sha256": None,
                "identity_status": "UNAVAILABLE",
                "observation_evidence": None,
                "bound_at": NOW,
            },
            ("PROFILE_ID_FALLBACK", "profile.alpha"),
            "UNAVAILABLE",
        ),
        (
            {
                "identity_status": "CONFIGURED_ONLY",
                "observed_account_id_sha256": None,
            },
            ("CATALOG_ACCOUNT_HASH", HASH_A),
            "CONFIGURED_ONLY",
        ),
    ],
)
def test_supported_bucket_shapes_and_canonical_identity(
    changes: dict[str, object], expected_bucket: tuple[str, str], expected_status: str
) -> None:
    binding = make_binding(**changes)

    assert binding.canonical_catalog_bucket == expected_bucket
    assert binding.identity_status == expected_status


def test_fixture_evidence_is_explicitly_test_only_and_round_trips() -> None:
    binding = make_binding(
        catalog_account_id_sha256=None,
        catalog_bucket_kind="PROFILE_ID_FALLBACK",
        observed_account_id_sha256=HASH_B,
        identity_status="OBSERVED_ONLY",
        observation_evidence=fixture_evidence(),
    )

    encoded = binding.model_dump_json()
    assert AttemptAccountBinding.model_validate_json(encoded) == binding
    assert isinstance(binding.scope, RunScope)
    assert binding.scope.model_dump(mode="json") == {
        "schema_version": 1,
        "project_id": "project.alpha",
        "task_id": "task.alpha",
        "run_id": "run.1",
    }
    assert "schema_version" in encoded


def test_schema_keeps_lineage_and_binding_evidence_required() -> None:
    schema = AttemptAccountBinding.model_json_schema()

    assert {
        "scope",
        "snapshot_id",
        "snapshot_sha256",
        "step_id",
        "attempt_id",
        "agent_id",
        "provider_id",
        "profile_id",
        "profile_revision",
        "catalog_settings_revision",
        "catalog_bucket_kind",
        "identity_status",
        "bound_at",
    }.issubset(schema["required"])


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"snapshot_sha256": "not-a-digest"}, "snapshot_sha256"),
        ({"catalog_settings_revision": 0}, "catalog_settings_revision"),
        ({"profile_revision": True}, "profile_revision"),
        ({"catalog_account_id_sha256": HASH_B}, "conflicts with the Catalog"),
        ({"identity_status": "OBSERVED_ONLY"}, "identity_status"),
        (
            {"catalog_bucket_kind": "SNAPSHOT_SHARED_QUOTA_ID"},
            "requires only shared_quota_id",
        ),
        (
            {"catalog_bucket_kind": "PROFILE_ID_FALLBACK"},
            "carries no Catalog hash",
        ),
        (
            {"bound_at": NOW - timedelta(seconds=1)},
            "cannot precede observation evidence",
        ),
        ({"profile_id": "pr" + chr(248) + "file.alpha"}, "profile_id"),
    ],
)
def test_rejects_malformed_or_inconsistent_binding(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        make_binding(**changes)


@pytest.mark.parametrize(
    "evidence",
    [
        ProviderObservationEvidence(
            source="READ_ONLY_SNAPSHOT",
            reference="arbitrary provider output",
            observed_at=NOW,
        ),
        ProviderObservationEvidence(
            source="TEST_FIXTURE",
            reference="runner test observation",
            observed_at=NOW,
            test_only=True,
            authorized_model_probe=True,
        ),
        ProviderObservationEvidence(
            source="READ_ONLY_SNAPSHOT",
            reference="codex app-server account/rateLimits/read 0.166.0",
            observed_at=NOW,
            test_only=True,
        ),
    ],
)
def test_rejects_unapproved_evidence_source_reference_or_labels(
    evidence: ProviderObservationEvidence,
) -> None:
    with pytest.raises(ValidationError, match="evidence"):
        make_binding(observation_evidence=evidence)


def test_account_hashes_are_not_exposed_by_repr_and_model_is_frozen() -> None:
    binding = make_binding()
    rendered = repr(binding)

    assert HASH_A not in rendered
    assert "c" * 64 not in rendered
    with pytest.raises(ValidationError, match="frozen"):
        binding.profile_id = "profile.other"


def test_rejects_extra_fields_and_non_ascii_evidence_reference() -> None:
    data = make_binding().model_dump(mode="python")
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AttemptAccountBinding.model_validate({**data, "unknown": "value"})

    evidence = codex_evidence().model_copy(
        update={"reference": "codex app-server account/rateLimits/read 0.166.0 " + chr(233)}
    )
    with pytest.raises(ValidationError, match="allowlisted"):
        make_binding(observation_evidence=evidence)


def test_rejects_missing_fixture_label_and_oversized_canonical_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence = {
        "source": "TEST_FIXTURE",
        "reference": "runner test observation",
        "observed_at": NOW,
    }
    with pytest.raises(ValidationError, match="test_only"):
        make_binding(observation_evidence=evidence)

    monkeypatch.setattr(binding_module, "_MAX_CANONICAL_BYTES", 128)
    with pytest.raises(ValidationError, match="byte limit"):
        make_binding()


def test_existing_attempt_default_serialization_remains_byte_identical() -> None:
    attempt = AttemptRecord(
        attempt_id="attempt.1",
        scope=RunScope(project_id="project.alpha", task_id="task.alpha", run_id="run.1"),
        step_id="step.1",
        agent_id="agent.alpha",
        provider_id="provider.codex",
        profile_id="profile.alpha",
        attempt_number=1,
        outcome="PENDING",
        created_at=datetime(2026, 11, 10, tzinfo=UTC),
        updated_at=datetime(2026, 11, 10, tzinfo=UTC),
    )

    assert attempt.model_dump_json() == (
        '{"schema_version":1,"attempt_id":"attempt.1","scope":{"schema_version":1,'
        '"project_id":"project.alpha","task_id":"task.alpha","run_id":"run.1"},'
        '"step_id":"step.1","agent_id":"agent.alpha","provider_id":"provider.codex",'
        '"profile_id":"profile.alpha","attempt_number":1,"outcome":"PENDING",'
        '"created_at":"2026-11-10T00:00:00Z","updated_at":"2026-11-10T00:00:00Z",'
        '"started_at":null,"finished_at":null}'
    )
