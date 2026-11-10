import warnings
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

import agent_harness.contracts.attempt_account_binding as binding_module
from agent_harness.contracts.attempt_account_binding import (
    AttemptAccountBinding,
    validate_attempt_account_binding,
)
from agent_harness.contracts.configuration import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
)
from agent_harness.contracts.execution import (
    AttemptRecord,
    ExecutionBundle,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.providers import ProviderObservationEvidence
from agent_harness.contracts.snapshot_digest import snapshot_sha256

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


def execution_bundle(*, shared_quota_id: str | None = "quota.shared") -> ExecutionBundle:
    scope = RunScope(project_id="project.alpha", task_id="task.alpha", run_id="run.1")
    role = RoleDefinition(role_id="role.alpha", revision=1, name="Test Role")
    profile = AccountProfile(
        profile_id="profile.alpha",
        revision=2,
        name="Test Profile",
        provider_id="provider.codex",
        shared_quota_id=shared_quota_id,
    )
    agent = AgentDefinition(
        agent_id="agent.alpha",
        revision=1,
        name="Test Agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=profile.provider_id,
        profile_id=profile.profile_id,
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.1",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Test only."
        ),
        project=ProjectDefinition(
            project_id=scope.project_id,
            config_revision=1,
            name="Test Project",
            workspace_ref="workspace:test",
            project_type="test",
            enabled_role_ids=(role.role_id,),
            enabled_agent_ids=(agent.agent_id,),
        ),
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )
    task = TaskRecord(
        task_id=scope.task_id,
        project_id=scope.project_id,
        snapshot_id=snapshot.snapshot_id,
        goal="Test binding context.",
        state="RUNNING",
        created_at=NOW,
        updated_at=NOW,
    )
    run = RunRecord(
        scope=scope,
        snapshot_id=snapshot.snapshot_id,
        state="RUNNING",
        created_at=NOW,
        updated_at=NOW,
    )
    step = StepRecord(
        step_id="step.1",
        scope=scope,
        description="Test step",
        agent_id=agent.agent_id,
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.1",
        scope=scope,
        step_id=step.step_id,
        agent_id=agent.agent_id,
        provider_id=agent.provider_id,
        profile_id=agent.profile_id,
        attempt_number=1,
        outcome="PENDING",
        created_at=NOW,
        updated_at=NOW,
    )
    return ExecutionBundle(
        snapshot=snapshot,
        task=task,
        run=run,
        steps=(step,),
        attempts=(attempt,),
    )


def binding_for(bundle: ExecutionBundle, **changes: object) -> AttemptAccountBinding:
    attempt = bundle.attempts[0]
    values: dict[str, object] = {
        "scope": bundle.run.scope,
        "snapshot_id": bundle.snapshot.snapshot_id,
        "snapshot_sha256": snapshot_sha256(bundle.snapshot),
        "step_id": attempt.step_id,
        "attempt_id": attempt.attempt_id,
        "agent_id": attempt.agent_id,
        "provider_id": attempt.provider_id,
        "profile_id": attempt.profile_id,
        "profile_revision": bundle.snapshot.profiles[0].revision,
    }
    values.update(changes)
    return make_binding(**values)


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


def test_context_validator_accepts_exact_bundle_and_pinned_shared_quota_claim() -> None:
    bundle = execution_bundle()
    binding = binding_for(bundle)
    binding_before = binding.model_dump(mode="python")
    bundle_before = bundle.model_dump(mode="python")

    validate_attempt_account_binding(binding, bundle)
    assert binding.model_dump(mode="python") == binding_before
    assert bundle.model_dump(mode="python") == bundle_before

    shared_binding = binding_for(
        bundle,
        catalog_account_id_sha256=None,
        catalog_bucket_kind="SNAPSHOT_SHARED_QUOTA_ID",
        shared_quota_id="quota.shared",
        observed_account_id_sha256=HASH_B,
        identity_status="OBSERVED_ONLY",
    )
    validate_attempt_account_binding(shared_binding, bundle)


@pytest.mark.parametrize(
    "changes",
    [
        ({"scope": {"project_id": "project.other", "task_id": "task.alpha", "run_id": "run.1"}}),
        ({"scope": {"project_id": "project.alpha", "task_id": "task.other", "run_id": "run.1"}}),
        (
            {
                "scope": {
                    "project_id": "project.alpha",
                    "task_id": "task.alpha",
                    "run_id": "run.other",
                }
            }
        ),
        ({"step_id": "step.other"}),
        ({"attempt_id": "attempt.other"}),
        ({"agent_id": "agent.other"}),
        ({"provider_id": "provider.other"}),
        ({"profile_id": "profile.other"}),
        ({"snapshot_id": "snapshot.other"}),
        ({"snapshot_sha256": HASH_B}),
        ({"profile_revision": 3}),
    ],
)
def test_context_validator_rejects_bundle_lineage_mismatches(changes: dict[str, object]) -> None:
    bundle = execution_bundle()
    binding = binding_for(bundle, **changes)

    with pytest.raises(
        ValueError,
        match="^Attempt account binding does not match the supplied execution bundle$",
    ) as error:
        validate_attempt_account_binding(binding, bundle)

    assert HASH_A not in str(error.value)
    assert HASH_B not in str(error.value)


def test_context_validator_checks_shared_quota_claim_against_pinned_profile() -> None:
    bundle = execution_bundle()
    binding = binding_for(
        bundle,
        catalog_account_id_sha256=None,
        catalog_bucket_kind="SNAPSHOT_SHARED_QUOTA_ID",
        shared_quota_id="quota.other",
        observed_account_id_sha256=HASH_B,
        identity_status="OBSERVED_ONLY",
    )

    with pytest.raises(ValueError, match="supplied execution bundle"):
        validate_attempt_account_binding(binding, bundle)

    fallback_binding = binding_for(
        bundle,
        catalog_account_id_sha256=None,
        catalog_bucket_kind="PROFILE_ID_FALLBACK",
        shared_quota_id=None,
        observed_account_id_sha256=None,
        identity_status="UNAVAILABLE",
        observation_evidence=None,
        bound_at=NOW,
    )
    with pytest.raises(ValueError, match="supplied execution bundle"):
        validate_attempt_account_binding(fallback_binding, bundle)


def test_context_validator_revalidates_constructed_models_and_missing_attempt() -> None:
    bundle = execution_bundle()
    binding = binding_for(bundle)
    unvalidated_data = binding.__dict__.copy()
    unvalidated_data["profile_revision"] = True
    unvalidated_binding = AttemptAccountBinding.model_construct(**unvalidated_data)
    with pytest.raises(ValueError, match="supplied execution bundle"):
        validate_attempt_account_binding(unvalidated_binding, bundle)

    no_attempt_data = bundle.__dict__.copy()
    no_attempt_data["attempts"] = ()
    no_attempt_bundle = ExecutionBundle.model_construct(**no_attempt_data)
    with pytest.raises(ValueError, match="supplied execution bundle"):
        validate_attempt_account_binding(binding, no_attempt_bundle)


def test_context_validator_suppresses_warnings_for_constructed_untrusted_models() -> None:
    bundle = execution_bundle()
    binding = binding_for(bundle)
    sentinel = "private-account-hash"

    unvalidated_binding_data = binding.model_dump(mode="python")
    unvalidated_binding_data["catalog_account_id_sha256"] = [sentinel]
    unvalidated_binding = AttemptAccountBinding.model_construct(**unvalidated_binding_data)

    unvalidated_bundle_data = bundle.__dict__.copy()
    unvalidated_bundle_data["attempts"] = ({"attempt_id": sentinel},)
    unvalidated_bundle = ExecutionBundle.model_construct(**unvalidated_bundle_data)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(
            ValueError,
            match="^Attempt account binding does not match the supplied execution bundle$",
        ) as binding_error:
            validate_attempt_account_binding(unvalidated_binding, bundle)
        with pytest.raises(
            ValueError,
            match="^Attempt account binding does not match the supplied execution bundle$",
        ) as bundle_error:
            validate_attempt_account_binding(binding, unvalidated_bundle)

    assert not caught
    assert sentinel not in str(binding_error.value)
    assert sentinel not in str(bundle_error.value)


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
