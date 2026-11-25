from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from product_catalog_fixtures import (
    GLOBAL,
    NOW,
    agent,
    open_catalog,
    profile,
    role,
    seed_product,
)

from agent_harness.contracts import (
    ConfigurationSnapshot,
    ProjectDefinition,
    RoleInstructionOverride,
)
from agent_harness.contracts.snapshot_digest import snapshot_sha256 as contract_snapshot_sha256
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.fixture_catalog import build_fixture_snapshot
from agent_harness.core.product_snapshot import (
    PRODUCT_WORKSPACE_REF,
    ProductSnapshotBuild,
    ProvenanceMismatch,
    ProvenanceMissing,
    SnapshotTestOnlyRefused,
    build_product_snapshot,
    check_snapshot_provenance,
    require_product_snapshot,
)
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.state import (
    ConfigurationStore,
    ProjectRevisionConflict,
    SaveResult,
    SnapshotConflict,
    SQLiteConfigurationStore,
)
from agent_harness.state.product_catalog import (
    CatalogRole,
    DefinitionTestOnlyRefused,
    ProductCatalog,
    ProductCatalogConflict,
    ProfileNotEnabled,
    ProvenanceClaimInvalid,
    ProvenanceRole,
    ResolvedCatalogSet,
    RoleApproval,
    RoleNotApproved,
    SnapshotProvenance,
    StoredRole,
    snapshot_sha256,
)

# Digest of a snapshot built by the accepted fixture catalog on develop 09eac48, before this slice.
_PINNED_FIXTURE_SNAPSHOT_SHA256 = "4737649e7e93d029b805cdb914112a025839142abe78f7504f3be6ff1c783d4b"


def config_store(tmp_path: Path) -> SQLiteConfigurationStore:
    return SQLiteConfigurationStore(tmp_path / "configuration.sqlite")


def build(
    catalog: ProductCatalog,
    store: ConfigurationStore,
    agent_ids: list[str],
    snapshot_id: str = "snapshot.one",
    created_at: datetime = NOW,
    project_name: str | None = "Alpha",
    project_type: str | None = "software",
) -> ProductSnapshotBuild:
    return build_product_snapshot(
        catalog,
        store,
        project_id="project.alpha",
        agent_ids=agent_ids,
        global_instructions=GLOBAL,
        snapshot_id=snapshot_id,
        created_at=created_at,
        project_name=project_name,
        project_type=project_type,
    )


def test_builds_valid_snapshot_and_saves_it(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog, profiles=("profile.home", "profile.work"))
    store = config_store(tmp_path)

    result = build(catalog, store, ["agent.work", "agent.home"])

    snapshot = result.snapshot
    # The accepted validator is satisfied (it runs on construction); sets match exactly.
    assert isinstance(
        ConfigurationSnapshot.model_validate_json(snapshot.model_dump_json()), ConfigurationSnapshot
    )
    assert [item.role_id for item in snapshot.roles] == ["role.dev"]
    assert [item.agent_id for item in snapshot.agents] == ["agent.home", "agent.work"]
    assert [item.profile_id for item in snapshot.profiles] == ["profile.home", "profile.work"]
    assert snapshot.project.workspace_ref == PRODUCT_WORKSPACE_REF == "task-workspace"
    assert snapshot.project.config_revision == 1
    assert snapshot.project.enabled_agent_ids == ("agent.home", "agent.work")
    assert (result.provenance_saved, result.project_saved, result.snapshot_saved) == (
        SaveResult.CREATED,
    ) * 3
    assert store.get_snapshot("project.alpha", "snapshot.one") == snapshot
    assert store.get_latest_project("project.alpha") == snapshot.project
    assert snapshot.developer_tool_policy_sha256 is None
    assert "developer_tool_policy_sha256" not in snapshot.model_dump_json()
    assert catalog.get_provenance("project.alpha", "snapshot.one") == result.provenance
    assert result.provenance.snapshot_sha256 == snapshot_sha256(snapshot)


def test_retry_is_idempotent_and_conflicts_are_detected(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    first = build(catalog, store, ["agent.home"])
    again = build(catalog, store, ["agent.home"])
    assert again.snapshot == first.snapshot
    assert (again.provenance_saved, again.project_saved, again.snapshot_saved) == (
        SaveResult.UNCHANGED,
    ) * 3

    # Same snapshot id with different content is refused before provenance is touched.
    with pytest.raises(SnapshotConflict):
        build(catalog, store, ["agent.home"], created_at=NOW + timedelta(seconds=1))
    assert store.get_snapshot("project.alpha", "snapshot.one") == first.snapshot
    assert catalog.get_provenance("project.alpha", "snapshot.one") == first.provenance


def test_conflicting_unprovenanced_snapshot_is_refused_before_provenance_write(
    tmp_path: Path,
) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    project = ProjectDefinition(
        project_id="project.alpha",
        config_revision=1,
        name="Alpha",
        workspace_ref=PRODUCT_WORKSPACE_REF,
        project_type="software",
    )
    store.save_project_revision(project, None)
    existing = ConfigurationSnapshot(
        snapshot_id="snapshot.one",
        created_at=NOW,
        global_instructions=GLOBAL,
        project=project,
    )
    store.save_snapshot(existing)

    with pytest.raises(SnapshotConflict):
        build(catalog, store, ["agent.home"])

    assert store.get_snapshot("project.alpha", "snapshot.one") == existing
    assert store.get_latest_project("project.alpha") == project
    assert catalog.get_provenance("project.alpha", "snapshot.one") is None


def test_project_revision_changes_only_when_the_enabled_set_changes(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog, profiles=("profile.home", "profile.work"))
    store = config_store(tmp_path)
    first = build(catalog, store, ["agent.home"])
    same_set = build(catalog, store, ["agent.home"], snapshot_id="snapshot.two")
    assert same_set.project_saved is SaveResult.UNCHANGED
    assert same_set.snapshot.project.config_revision == 1

    grown = build(catalog, store, ["agent.home", "agent.work"], snapshot_id="snapshot.three")
    assert grown.snapshot.project.config_revision == 2
    assert grown.project_saved is SaveResult.CREATED
    assert store.get_latest_project("project.alpha") == grown.snapshot.project
    # The earlier snapshot keeps its pinned revision and content.
    assert store.get_snapshot("project.alpha", "snapshot.one") == first.snapshot
    assert first.snapshot.project.config_revision == 1

    shrunk = build(catalog, store, ["agent.work"], snapshot_id="snapshot.four")
    assert shrunk.snapshot.project.config_revision == 3
    assert shrunk.snapshot.project.enabled_agent_ids == ("agent.work",)


def test_existing_project_is_kept_workspace_ref_is_fixed_and_stale_overrides_dropped(
    tmp_path: Path,
) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    store.save_project_revision(
        ProjectDefinition(
            project_id="project.alpha",
            config_revision=1,
            name="Alpha",
            workspace_ref="legacy-workspace",
            project_type="software",
            instructions="keep me",
            role_instruction_overrides=(
                RoleInstructionOverride(role_id="role.dev", instructions="dev"),
                RoleInstructionOverride(role_id="role.gone", instructions="gone"),
            ),
        ),
        None,
    )
    result = build(catalog, store, ["agent.home"], project_name=None, project_type=None)
    project = result.snapshot.project
    assert project.config_revision == 2
    assert project.workspace_ref == "task-workspace"
    assert project.instructions == "keep me"
    assert [item.role_id for item in project.role_instruction_overrides] == ["role.dev"]


def test_new_and_existing_project_argument_rules(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    with pytest.raises(ValueError, match="project_name"):
        build(catalog, store, ["agent.home"], project_name=None, project_type=None)
    build(catalog, store, ["agent.home"])
    with pytest.raises(ValueError, match="must match"):
        build(catalog, store, ["agent.home"], snapshot_id="snapshot.two", project_name="Other")


def test_project_with_extensions_is_refused(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    store.save_project_revision(
        ProjectDefinition(
            project_id="project.alpha",
            config_revision=1,
            name="Alpha",
            workspace_ref="ws",
            project_type="software",
            enabled_skill_ids=("skill.one",),
        ),
        None,
    )
    with pytest.raises(ValueError, match="extension"):
        build(catalog, store, ["agent.home"], project_name=None, project_type=None)


def test_stale_project_revision_race_raises_the_config_store_conflict(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog, profiles=("profile.home", "profile.work"))
    store = config_store(tmp_path)
    build(catalog, store, ["agent.home"])

    class Racing:
        """A configuration store whose project head moves between the builder's read and write."""

        def __init__(self) -> None:
            self.raced = False

        def __getattr__(self, name: str) -> object:
            return getattr(store, name)

        def get_latest_project(self, project_id: str) -> ProjectDefinition | None:
            latest = store.get_latest_project(project_id)
            if not self.raced:
                self.raced = True
                assert latest is not None
                store.save_project_revision(
                    latest.model_copy(update={"config_revision": 2, "instructions": "raced"}), 1
                )
            return latest

    with pytest.raises(ProjectRevisionConflict):
        build(catalog, Racing(), ["agent.home", "agent.work"], snapshot_id="snapshot.race")  # type: ignore[arg-type]

    orphan = catalog.get_provenance("project.alpha", "snapshot.race")
    assert orphan is not None
    with pytest.raises(ProductCatalogConflict):
        build(catalog, store, ["agent.home", "agent.work"], snapshot_id="snapshot.race")
    assert store.get_snapshot("project.alpha", "snapshot.race") is None


# Refusals


def test_unapproved_role_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    catalog.put_role(role(), None)
    catalog.put_profile(profile(), None)
    catalog.put_agent(agent(), None)
    store = config_store(tmp_path)
    with pytest.raises(RoleNotApproved):
        build(catalog, store, ["agent.home"])
    assert store.get_latest_project("project.alpha") is None
    assert catalog.get_provenance("project.alpha", "snapshot.one") is None


def test_disabled_profile_cannot_join_a_new_snapshot(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    catalog.put_profile(profile(settings_revision=2, enabled=False), 1)
    with pytest.raises(ProfileNotEnabled):
        build(catalog, config_store(tmp_path), ["agent.home"])


def test_test_only_snapshot_needs_opt_in_and_is_marked_in_provenance(tmp_path: Path) -> None:
    store = config_store(tmp_path)
    opted = open_catalog(tmp_path, opt_in=True)
    opted.put_role(role("role.fixture", status="TEST_ONLY"), None)
    opted.put_profile(profile(), None)
    opted.put_agent(agent("agent.fixture", role_id="role.fixture", status="TEST_ONLY"), None)
    plain = open_catalog(tmp_path)
    with pytest.raises(DefinitionTestOnlyRefused):
        build(plain, store, ["agent.fixture"])
    assert store.get_latest_project("project.alpha") is None

    result = build(opted, store, ["agent.fixture"])
    assert result.provenance.test_only is True
    assert [(item.role_id, item.status) for item in result.provenance.roles] == [
        ("role.fixture", "TEST_ONLY")
    ]
    # The guard the runner uses for any non-fake adapter.
    with pytest.raises(SnapshotTestOnlyRefused):
        require_product_snapshot(opted, result.snapshot)
    assert check_snapshot_provenance(opted, result.snapshot).test_only is True
    # A catalog without the opt-in cannot even record such a provenance.
    with pytest.raises(DefinitionTestOnlyRefused):
        plain.put_provenance(result.provenance.model_copy(update={"snapshot_id": "snapshot.x"}))


def test_product_snapshot_passes_the_guard_and_carries_approval_facts(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    result = build(catalog, config_store(tmp_path), ["agent.home"])
    assert require_product_snapshot(catalog, result.snapshot) == result.provenance
    (provenance_role,) = result.provenance.roles
    assert provenance_role.status == "PRODUCT"
    assert provenance_role.approval is not None
    assert (provenance_role.approval.actor, provenance_role.approval.approved_at) == (
        "user.owner",
        NOW,
    )
    (provenance_agent,) = result.provenance.agents
    assert (provenance_agent.agent_id, provenance_agent.status) == ("agent.home", "PRODUCT")
    # Later revocation does not rewrite the recorded fact; the live check carries it.
    catalog.revoke_role_approval(
        "role.dev", 1, actor="user.owner", at=NOW + timedelta(hours=1), expected_events=1
    )
    assert catalog.get_provenance("project.alpha", "snapshot.one") == result.provenance
    assert catalog.get_live_restrictions("role.dev", 1, "profile.home").permits_attempt is False


# Provenance integrity


def test_provenance_is_immutable_by_key(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    result = build(catalog, config_store(tmp_path), ["agent.home"])
    provenance = result.provenance
    assert catalog.put_provenance(provenance) is SaveResult.UNCHANGED
    changed = provenance.model_copy(update={"snapshot_sha256": "0" * 64})
    with pytest.raises(ProductCatalogConflict):
        catalog.put_provenance(changed)
    assert catalog.get_provenance("project.alpha", "snapshot.one") == provenance

    path = tmp_path / "product-catalog.sqlite"
    connection = sqlite3.connect(path)
    try:
        for statement in ("UPDATE provenance SET payload = '{}'", "DELETE FROM provenance"):
            with pytest.raises(sqlite3.DatabaseError, match="immutable"):
                connection.execute(statement)
    finally:
        connection.close()
    # The same snapshot id under another Project is a different key.
    other = provenance.model_copy(update={"project_id": "project.beta"})
    assert catalog.put_provenance(other) is SaveResult.CREATED


def test_provenance_validation_rules() -> None:
    base = {
        "project_id": "project.alpha",
        "snapshot_id": "snapshot.one",
        "snapshot_sha256": "a" * 64,
        "recorded_at": NOW,
    }
    with pytest.raises(ValueError, match="approval"):
        SnapshotProvenance.model_validate(
            {
                **base,
                "roles": [{"role_id": "role.dev", "role_revision": 1, "status": "PRODUCT"}],
                "agents": [],
            }
        )
    with pytest.raises(ValueError, match="listed Role"):
        SnapshotProvenance.model_validate(
            {
                **base,
                "roles": [],
                "agents": [
                    {
                        "agent_id": "agent.home",
                        "agent_revision": 1,
                        "role_id": "role.dev",
                        "role_revision": 1,
                        "profile_id": "profile.home",
                        "status": "PRODUCT",
                    }
                ],
            }
        )


def test_guard_fails_closed_on_missing_or_mismatching_provenance(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    result = build(catalog, config_store(tmp_path), ["agent.home"])
    snapshot = result.snapshot

    foreign = snapshot.model_copy(update={"snapshot_id": "snapshot.unrecorded"})
    with pytest.raises(ProvenanceMissing):
        require_product_snapshot(catalog, foreign)

    swapped = snapshot.model_copy(
        update={
            "global_instructions": snapshot.global_instructions.model_copy(update={"text": "t"})
        }
    )
    with pytest.raises(ProvenanceMismatch, match="digest"):
        require_product_snapshot(catalog, swapped)

    # A provenance whose digest is right but whose listing is not the snapshot's. The Agent
    # head moves to revision 2, so a claim of revision 2 is a stored fact the snapshot lacks.
    catalog.put_agent(agent(revision=2), 1)
    wrong = result.provenance.model_copy(update={"snapshot_id": "snapshot.listing"})
    forged_snapshot = snapshot.model_copy(update={"snapshot_id": "snapshot.listing"})
    wrong = wrong.model_copy(update={"snapshot_sha256": snapshot_sha256(forged_snapshot)})
    listing = wrong.model_copy(
        update={"agents": (wrong.agents[0].model_copy(update={"agent_revision": 2}),)}
    )
    catalog.put_provenance(listing)
    with pytest.raises(ProvenanceMismatch, match="Roles or Agents"):
        require_product_snapshot(catalog, forged_snapshot)


def _forged_provenance_for(
    result: ProductSnapshotBuild, snapshot_id: str
) -> tuple[ConfigurationSnapshot, SnapshotProvenance]:
    snapshot = result.snapshot.model_copy(update={"snapshot_id": snapshot_id})
    provenance = result.provenance.model_copy(
        update={"snapshot_id": snapshot_id, "snapshot_sha256": snapshot_sha256(snapshot)}
    )
    return snapshot, provenance


def test_forged_product_claim_for_a_test_only_role_fails_closed(tmp_path: Path) -> None:
    """Probe P1: a hand-written record claiming PRODUCT and an invented approval."""
    store = config_store(tmp_path)
    opted = open_catalog(tmp_path, opt_in=True)
    opted.put_role(role("role.fixture", status="TEST_ONLY"), None)
    opted.put_profile(profile(), None)
    opted.put_agent(agent("agent.fixture", role_id="role.fixture", status="TEST_ONLY"), None)
    real = build(opted, store, ["agent.fixture"])
    snapshot, provenance = _forged_provenance_for(real, "snapshot.forged")
    forged = provenance.model_copy(
        update={
            "roles": (
                ProvenanceRole(
                    role_id="role.fixture",
                    role_revision=1,
                    status="PRODUCT",
                    approval=RoleApproval(
                        role_id="role.fixture",
                        role_revision=1,
                        sequence=1,
                        actor="user.owner",
                        approved_at=NOW,
                    ),
                ),
            ),
            "agents": (provenance.agents[0].model_copy(update={"status": "PRODUCT"}),),
        }
    )
    with pytest.raises(ProvenanceClaimInvalid, match="Role differs"):
        opted.put_provenance(forged)
    assert opted.get_provenance("project.alpha", "snapshot.forged") is None
    with pytest.raises(ProvenanceMissing):
        require_product_snapshot(opted, snapshot)

    # Even a record written around the API is caught by the guard.
    connection = sqlite3.connect(tmp_path / "product-catalog.sqlite")
    try:
        connection.execute(
            "INSERT INTO provenance(project_id, snapshot_id, payload) VALUES (?, ?, ?)",
            ("project.alpha", "snapshot.forged", forged.model_dump_json()),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(ProvenanceMismatch, match="claims differ"):
        require_product_snapshot(opted, snapshot)


def test_forged_approval_facts_and_agent_claims_are_refused(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    catalog.revoke_role_approval(
        "role.dev", 1, actor="user.owner", at=NOW + timedelta(hours=1), expected_events=1
    )
    catalog.approve_role(
        "role.dev", 1, actor="user.second", at=NOW + timedelta(hours=2), expected_events=2
    )
    real = build(catalog, config_store(tmp_path), ["agent.home"])
    (role_entry,) = real.provenance.roles
    assert role_entry.approval is not None and role_entry.approval.sequence == 3
    _, provenance = _forged_provenance_for(real, "snapshot.forged")
    approval = role_entry.approval

    def forged_with(**changes: object) -> SnapshotProvenance:
        return provenance.model_copy(
            update={
                "roles": (
                    role_entry.model_copy(update={"approval": approval.model_copy(update=changes)}),
                )
            }
        )

    for changes, message in (
        ({"actor": "user.other"}, "stored event"),
        ({"approved_at": NOW}, "stored event"),
        ({"sequence": 2}, "stored event"),  # the stored event 2 is a REVOKED fact
        ({"sequence": 4}, "not a stored event"),
    ):
        with pytest.raises(ProvenanceClaimInvalid, match=message):
            catalog.put_provenance(forged_with(**changes))

    status_claim = provenance.model_copy(
        update={"agents": (provenance.agents[0].model_copy(update={"status": "TEST_ONLY"}),)}
    )
    with pytest.raises(DefinitionTestOnlyRefused):
        catalog.put_provenance(status_claim)  # the opt-in refusal still comes first
    agent_claim = provenance.model_copy(
        update={"agents": (provenance.agents[0].model_copy(update={"profile_id": "profile.x"}),)}
    )
    with pytest.raises(ProvenanceClaimInvalid, match="Agent differs"):
        catalog.put_provenance(agent_claim)
    future = provenance.model_copy(
        update={"agents": (provenance.agents[0].model_copy(update={"agent_revision": 5}),)}
    )
    with pytest.raises(ProvenanceClaimInvalid, match="not stored"):
        catalog.put_provenance(future)
    # The genuine record (the latest approval event) is accepted.
    assert catalog.put_provenance(provenance) is SaveResult.CREATED


def test_provenance_is_written_before_the_snapshot_so_a_crash_leaves_no_unguarded_snapshot(
    tmp_path: Path,
) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    real = config_store(tmp_path)

    class Crashing:
        def __getattr__(self, name: str) -> object:
            return getattr(real, name)

        def save_snapshot(self, snapshot: ConfigurationSnapshot) -> SaveResult:
            raise RuntimeError("simulated crash before the snapshot write")

    with pytest.raises(RuntimeError):
        build(catalog, Crashing(), ["agent.home"])  # type: ignore[arg-type]
    assert real.get_snapshot("project.alpha", "snapshot.one") is None
    assert catalog.get_provenance("project.alpha", "snapshot.one") is not None

    # Re-invocation completes the remaining writes.
    result = build(catalog, real, ["agent.home"])
    assert result.provenance_saved is SaveResult.UNCHANGED
    assert result.project_saved is SaveResult.UNCHANGED
    assert result.snapshot_saved is SaveResult.CREATED
    assert require_product_snapshot(catalog, result.snapshot)


def test_conflicting_existing_snapshot_is_reported_by_the_configuration_store(
    tmp_path: Path,
) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    store = config_store(tmp_path)
    build(catalog, store, ["agent.home"])
    # Same provenance key content (same arguments) but a stored snapshot that differs.
    other_catalog_dir = tmp_path / "other"
    other_catalog_dir.mkdir()
    other = open_catalog(other_catalog_dir)
    seed_product(other)
    other.put_profile(profile(settings_revision=2, revision=2), 1)
    other.put_agent(agent(revision=2), 1)
    with pytest.raises(SnapshotConflict):
        build(other, store, ["agent.home"])


# Existing digests stay unchanged


def test_existing_fixture_snapshot_digest_is_unchanged() -> None:
    project = ProjectDefinition(
        project_id="project.pin",
        config_revision=1,
        name="Pin",
        workspace_ref="ws",
        project_type="x",
        enabled_role_ids=("fixture.role",),
        enabled_agent_ids=("fixture.agent",),
    )
    snapshot = build_fixture_snapshot(
        project,
        snapshot_id="snapshot.pin",
        created_at=datetime(2026, 11, 4, tzinfo=UTC),
        fixture_test_only=True,
    )
    digest = hashlib.sha256(snapshot.model_dump_json().encode()).hexdigest()
    assert digest == _PINNED_FIXTURE_SNAPSHOT_SHA256
    assert snapshot_sha256(snapshot) == digest
    assert contract_snapshot_sha256(snapshot) == digest
    assert contract_snapshot_sha256 is snapshot_sha256


def test_absent_developer_policy_keeps_legacy_snapshot_encoding() -> None:
    snapshot = build_fixture_snapshot(
        ProjectDefinition(
            project_id="project.pin",
            config_revision=1,
            name="Pin",
            workspace_ref="ws",
            project_type="x",
            enabled_role_ids=("fixture.role",),
            enabled_agent_ids=("fixture.agent",),
        ),
        snapshot_id="snapshot.pin",
        created_at=datetime(2026, 11, 4, tzinfo=UTC),
        fixture_test_only=True,
    )
    assert snapshot.developer_tool_policy_sha256 is None
    assert "developer_tool_policy_sha256" not in snapshot.model_dump_json()
    assert snapshot_sha256(snapshot) == _PINNED_FIXTURE_SNAPSHOT_SHA256


def test_explicit_policy_is_pinned_before_provenance_and_mismatches_write_nothing(
    tmp_path: Path,
) -> None:
    role_record = StoredRole(
        definition=CatalogRole(role=developer_role(), status="PRODUCT"),
        approval=RoleApproval(
            role_id=DEVELOPER_ROLE_ID,
            role_revision=1,
            sequence=1,
            actor="offline-fixture",
            approved_at=NOW,
        ),
        approval_event_count=1,
    )
    profile_record = profile("profile.dev", provider_id="provider.codex")
    agent_record = agent(
        "agent.dev",
        role_id=DEVELOPER_ROLE_ID,
        provider_id="provider.codex",
        profile_id="profile.dev",
    )
    resolved = ResolvedCatalogSet(
        roles=(role_record,), agents=(agent_record,), profiles=(profile_record,)
    )

    class CatalogFacts:
        def __init__(self) -> None:
            self.provenance: dict[tuple[str, str], SnapshotProvenance] = {}

        def resolve_enabled_set(self, _agent_ids: object) -> ResolvedCatalogSet:
            return resolved

        def put_provenance(self, value: SnapshotProvenance) -> SaveResult:
            key = (value.project_id, value.snapshot_id)
            if key in self.provenance:
                if self.provenance[key] != value:
                    raise AssertionError("unexpected provenance conflict")
                return SaveResult.UNCHANGED
            self.provenance[key] = value
            return SaveResult.CREATED

        def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
            return self.provenance.get((project_id, snapshot_id))

        def verify_provenance(self, value: SnapshotProvenance) -> None:
            if self.provenance.get((value.project_id, value.snapshot_id)) != value:
                raise AssertionError("provenance facts differ")

    catalog = cast(ProductCatalog, CatalogFacts())
    store = config_store(tmp_path)
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.policy",
        files=WorkspaceFilePolicy(),
    )

    result = build_product_snapshot(
        catalog,
        store,
        project_id="project.alpha",
        agent_ids=["agent.dev"],
        global_instructions=GLOBAL,
        snapshot_id="snapshot.policy",
        created_at=NOW,
        project_name="Alpha",
        project_type="software",
        developer_tool_policy=policy,
    )
    assert result.snapshot.developer_tool_policy_sha256 == policy.sha256
    assert result.provenance.snapshot_sha256 == snapshot_sha256(result.snapshot)
    assert check_snapshot_provenance(catalog, result.snapshot) == result.provenance

    wrong_project_policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.mismatch",
        files=WorkspaceFilePolicy(),
    )
    with pytest.raises(ValueError, match="Project"):
        build_product_snapshot(
            catalog,
            store,
            project_id="project.other",
            agent_ids=["agent.dev"],
            global_instructions=GLOBAL,
            snapshot_id="snapshot.mismatch",
            created_at=NOW,
            project_name="Other",
            project_type="software",
            developer_tool_policy=wrong_project_policy,
        )
    assert catalog.get_provenance("project.other", "snapshot.mismatch") is None
    assert store.get_latest_project("project.other") is None
    assert store.get_snapshot("project.other", "snapshot.mismatch") is None

    with pytest.raises(ValueError, match="snapshot"):
        build_product_snapshot(
            catalog,
            store,
            project_id="project.alpha",
            agent_ids=["agent.dev"],
            global_instructions=GLOBAL,
            snapshot_id="snapshot.other",
            created_at=NOW,
            developer_tool_policy=policy,
        )
    assert catalog.get_provenance("project.alpha", "snapshot.other") is None
    assert store.get_snapshot("project.alpha", "snapshot.other") is None
