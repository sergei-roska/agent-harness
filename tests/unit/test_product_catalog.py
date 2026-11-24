from __future__ import annotations

import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from product_catalog_fixtures import NOW, agent, open_catalog, profile, role, seed_product

from agent_harness.state import (
    SaveResult,
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_catalog import (
    CatalogReferenceError,
    DefinitionTestOnlyRefused,
    ProductCatalogConflict,
    ProfileNotEnabled,
    ProjectRepositoryRecord,
    ProjectRunnerLimits,
    RoleNotApproved,
)
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

_FORMAT_APPLICATION_ID = 1096111184
_OTHER_APPLICATION_IDS = {
    0x41484353,  # configuration store
    *range(1096111173, 1096111184),  # execution ... cancellations and the offline graph
}


def test_existing_only_catalog_does_not_initialize_an_absent_path(tmp_path: Path) -> None:
    path = tmp_path / "product-catalog.sqlite"

    with pytest.raises(StorageUnavailable):
        SQLiteProductCatalog(path, existing_only=True)

    assert not path.exists()


def header(path: Path) -> tuple[int, int]:
    connection = sqlite3.connect(path)
    try:
        return (
            connection.execute("PRAGMA application_id").fetchone()[0],
            connection.execute("PRAGMA user_version").fetchone()[0],
        )
    finally:
        connection.close()


def execute(path: Path, sql: str, *params: object) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(sql, params)
        connection.commit()
    finally:
        connection.close()


# Format and version


def test_new_database_has_unique_header_and_reopens(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    catalog.put_profile(profile(), None)
    path = tmp_path / "product-catalog.sqlite"
    assert header(path) == (_FORMAT_APPLICATION_ID, 1)
    assert _FORMAT_APPLICATION_ID not in _OTHER_APPLICATION_IDS
    assert open_catalog(tmp_path).get_profile("profile.home") == profile()


def test_foreign_and_newer_formats_are_refused_without_mutation(tmp_path: Path) -> None:
    config_path = tmp_path / "configuration.sqlite"
    SQLiteConfigurationStore(config_path)
    before = config_path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(config_path)
    assert config_path.read_bytes() == before

    catalog_path = tmp_path / "product-catalog.sqlite"
    open_catalog(tmp_path)
    before = catalog_path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteConfigurationStore(catalog_path)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(catalog_path)
    assert catalog_path.read_bytes() == before

    execute(catalog_path, "PRAGMA user_version = 2")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(catalog_path)


def test_nonempty_unrelated_and_non_sqlite_files_are_refused(tmp_path: Path) -> None:
    unrelated = tmp_path / "unrelated.sqlite"
    execute(unrelated, "CREATE TABLE other(x)")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(unrelated)
    garbage = tmp_path / "garbage.sqlite"
    garbage.write_bytes(b"not a database" * 50)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(garbage)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE extra(x)",
        "DROP TRIGGER roles_update",
        "DROP TRIGGER provenance_delete",
        "UPDATE metadata SET value = '2' WHERE key = 'format_version'",
        "UPDATE metadata SET value = 'other' WHERE key = 'format_id'",
    ],
)
def test_schema_tampering_is_refused_at_open(tmp_path: Path, statement: str) -> None:
    open_catalog(tmp_path)
    path = tmp_path / "product-catalog.sqlite"
    execute(path, statement)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(path)


def test_weakened_table_definition_is_refused_at_open(tmp_path: Path) -> None:
    open_catalog(tmp_path)
    path = tmp_path / "product-catalog.sqlite"
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA writable_schema = ON")
        connection.execute(
            "UPDATE sqlite_master SET sql = replace(sql, 'CHECK(revision > 0)', '') "
            "WHERE name = 'roles'"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(path)


def test_constructor_argument_validation(tmp_path: Path) -> None:
    path = tmp_path / "x.sqlite"
    with pytest.raises(TypeError):
        SQLiteProductCatalog(str(path))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        SQLiteProductCatalog(path, test_only_opt_in=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SQLiteProductCatalog(path, timeout=0)


def test_fresh_interpreter_imports_each_module_first() -> None:
    for module in (
        "agent_harness.state.product_catalog",
        "agent_harness.state.sqlite_product_catalog",
        "agent_harness.core.product_snapshot",
    ):
        subprocess.run([sys.executable, "-I", "-c", f"import {module}"], check=True)


# CAS revisions


def test_profile_cas_and_definition_rules(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    assert catalog.put_profile(profile(), None) is SaveResult.CREATED
    assert catalog.put_profile(profile(), None) is SaveResult.UNCHANGED
    with pytest.raises(ProductCatalogConflict):
        catalog.put_profile(profile(settings_revision=2, enabled=False), None)
    with pytest.raises(ProductCatalogConflict):
        catalog.put_profile(profile(settings_revision=3, enabled=False), 2)
    with pytest.raises(ProductCatalogConflict):
        catalog.put_profile(profile(settings_revision=2, enabled=False), 2)
    assert catalog.put_profile(profile(settings_revision=2, enabled=False), 1) is SaveResult.CREATED
    # Stale writer loses; the head is unchanged.
    with pytest.raises(ProductCatalogConflict):
        catalog.put_profile(profile(settings_revision=2, allow_credit_use=True), 1)
    stored = catalog.get_profile("profile.home")
    assert stored is not None and stored.enabled is False and stored.settings_revision == 2

    renamed = profile(settings_revision=3).model_copy(
        update={"profile": profile().profile.model_copy(update={"name": "renamed"})}
    )
    with pytest.raises(ProductCatalogConflict, match="without a new revision"):
        catalog.put_profile(renamed, 2)
    bumped = profile(settings_revision=3, revision=2).model_copy(
        update={"profile": profile(revision=2).profile.model_copy(update={"name": "renamed"})}
    )
    assert catalog.put_profile(bumped, 2) is SaveResult.CREATED
    with pytest.raises(ProductCatalogConflict, match="cannot decrease"):
        catalog.put_profile(profile(settings_revision=4, revision=1), 3)
    with pytest.raises(ProductCatalogConflict, match="provider"):
        catalog.put_profile(profile(settings_revision=4, revision=3, provider_id="provider.b"), 3)


def test_profile_credit_switch_defaults_off_and_root_is_validated() -> None:
    assert profile().allow_credit_use is False
    with pytest.raises(ValueError):
        profile().model_copy().__class__.model_validate(
            {**profile().model_dump(), "profiles_root_ref": "relative/profiles"}
        )
    with pytest.raises(ValueError):
        profile().model_copy().__class__.model_validate(
            {**profile().model_dump(), "profiles_root_ref": "/a/../b"}
        )


def test_role_revisions_are_consecutive_and_immutable(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    assert catalog.put_role(role(), None) is SaveResult.CREATED
    assert catalog.put_role(role(), None) is SaveResult.UNCHANGED
    with pytest.raises(ProductCatalogConflict):
        catalog.put_role(role(revision=3), 1)
    with pytest.raises(ProductCatalogConflict):
        catalog.put_role(role(revision=2), None)
    changed = role().model_copy(update={"role": role().role.model_copy(update={"name": "other"})})
    with pytest.raises(ProductCatalogConflict, match="different data"):
        catalog.put_role(changed, None)
    assert catalog.put_role(role(revision=2), 1) is SaveResult.CREATED
    assert [item.definition.role.revision for item in catalog.list_roles()] == [1, 2]
    with pytest.raises(ProductCatalogConflict):
        catalog.put_role(role("role.new", revision=2), None)


def test_agent_revisions_references_and_uniqueness(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    with pytest.raises(CatalogReferenceError, match="Role"):
        catalog.put_agent(agent(), None)
    catalog.put_role(role(), None)
    with pytest.raises(CatalogReferenceError, match="profile"):
        catalog.put_agent(agent(), None)
    catalog.put_profile(profile(), None)
    with pytest.raises(CatalogReferenceError, match="provider"):
        catalog.put_agent(agent(provider_id="provider.other"), None)
    with pytest.raises(ProductCatalogConflict):
        catalog.put_agent(agent(revision=2), 1)
    assert catalog.put_agent(agent(), None) is SaveResult.CREATED
    assert catalog.put_agent(agent(), None) is SaveResult.UNCHANGED
    with pytest.raises(ProductCatalogConflict, match="one Agent per Role revision and profile"):
        catalog.put_agent(agent("agent.second"), None)
    with pytest.raises(ProductCatalogConflict):
        catalog.put_agent(agent(revision=3, priority=5), 2)
    assert catalog.put_agent(agent(revision=2, priority=5), 1) is SaveResult.CREATED
    stored = catalog.get_agent("agent.home")
    assert stored is not None and stored.agent.priority == 5
    with pytest.raises(ProductCatalogConflict):
        catalog.put_agent(agent(revision=3, priority=6), 1)


def test_agent_status_must_not_exceed_its_role_status(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path, opt_in=True)
    catalog.put_role(role(status="TEST_ONLY"), None)
    catalog.put_profile(profile(), None)
    with pytest.raises(CatalogReferenceError, match="PRODUCT Role"):
        catalog.put_agent(agent(status="PRODUCT"), None)
    assert catalog.put_agent(agent(status="TEST_ONLY"), None) is SaveResult.CREATED


def test_repository_settings_cas_and_conversion(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    record = ProjectRepositoryRecord(
        project_id="project.alpha",
        settings_revision=1,
        repository_path="/srv/repos/alpha",
        base_branch="main",
    )
    assert catalog.get_repository("project.alpha") is None
    assert catalog.put_repository(record, None) is SaveResult.CREATED
    assert catalog.put_repository(record, None) is SaveResult.UNCHANGED
    settings = catalog.get_repository("project.alpha")
    assert settings is not None
    assert settings.to_settings().repository_path == Path("/srv/repos/alpha")
    second = record.model_copy(update={"settings_revision": 2, "base_branch": "develop"})
    with pytest.raises(ProductCatalogConflict):
        catalog.put_repository(second, None)
    assert catalog.put_repository(second, 1) is SaveResult.CREATED
    with pytest.raises(ProductCatalogConflict):
        catalog.put_repository(second.model_copy(update={"settings_revision": 3}), 1)
    for bad in (
        {"repository_path": "relative/repo"},
        {"repository_path": "/a/../b"},
        {"base_branch": "bad..branch"},
        {"base_branch": "-option"},
    ):
        with pytest.raises(ValueError):
            ProjectRepositoryRecord.model_validate({**record.model_dump(), **bad})


def test_runner_limits_defaults_cas_and_bounds(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    default = catalog.get_limits("project.alpha")
    assert (
        default.settings_revision,
        default.max_attempts_per_step,
        default.max_steps_per_run,
        default.max_model_turns_per_task,
    ) == (0, 3, 4, 8)
    with pytest.raises(ValueError):
        catalog.put_limits(default, None)
    first = ProjectRunnerLimits(
        project_id="project.alpha", settings_revision=1, max_steps_per_run=2
    )
    assert catalog.put_limits(first, None) is SaveResult.CREATED
    assert catalog.get_limits("project.alpha") == first
    with pytest.raises(ProductCatalogConflict):
        catalog.put_limits(first.model_copy(update={"settings_revision": 2}), None)
    assert (
        catalog.put_limits(
            first.model_copy(update={"settings_revision": 2, "max_model_turns_per_task": 20}), 1
        )
        is SaveResult.CREATED
    )
    for bad in (
        {"max_attempts_per_step": 0},
        {"max_steps_per_run": 11},
        {"max_model_turns_per_task": 101},
    ):
        with pytest.raises(ValueError):
            ProjectRunnerLimits.model_validate({**first.model_dump(), **bad})
    # Another Project still has the defaults.
    assert catalog.get_limits("project.beta").settings_revision == 0


def test_two_connections_race_one_cas_winner(tmp_path: Path) -> None:
    first = open_catalog(tmp_path)
    second = open_catalog(tmp_path)
    first.put_profile(profile(), None)
    first.put_profile(profile(settings_revision=2, enabled=False), 1)
    with pytest.raises(ProductCatalogConflict):
        second.put_profile(profile(settings_revision=2, allow_credit_use=True), 1)
    stored = second.get_profile("profile.home")
    assert stored is not None and stored.enabled is False and stored.allow_credit_use is False


# TEST_ONLY and approval


def test_test_only_role_and_agent_are_refused_without_opt_in(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    assert catalog.test_only_opt_in is False
    with pytest.raises(DefinitionTestOnlyRefused):
        catalog.put_role(role(status="TEST_ONLY"), None)
    catalog.put_role(role(), None)
    catalog.put_profile(profile(), None)
    with pytest.raises(DefinitionTestOnlyRefused):
        catalog.put_agent(agent(status="TEST_ONLY"), None)
    assert catalog.list_roles()[0].definition.status == "PRODUCT"
    assert catalog.list_agents() == ()


def test_opt_in_catalog_stores_test_only_but_plain_reopen_cannot_enable_it(
    tmp_path: Path,
) -> None:
    opted = open_catalog(tmp_path, opt_in=True)
    assert opted.test_only_opt_in is True
    opted.put_role(role("role.fixture", status="TEST_ONLY"), None)
    opted.put_profile(profile(), None)
    opted.put_agent(agent("agent.fixture", role_id="role.fixture", status="TEST_ONLY"), None)
    assert [
        item.agent.agent_id for item in opted.resolve_enabled_set(["agent.fixture"]).agents
    ] == ["agent.fixture"]
    plain = open_catalog(tmp_path)
    assert plain.get_role("role.fixture", 1) is not None  # reads never need the opt-in
    with pytest.raises(DefinitionTestOnlyRefused):
        plain.resolve_enabled_set(["agent.fixture"])
    restrictions = plain.get_live_restrictions("role.fixture", 1, "profile.home")
    assert restrictions.permits_attempt is False
    assert opted.get_live_restrictions("role.fixture", 1, "profile.home").permits_attempt is True


def test_unapproved_and_revoked_product_role_cannot_be_enabled(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    catalog.put_role(role(), None)
    catalog.put_profile(profile(), None)
    catalog.put_agent(agent(), None)
    with pytest.raises(RoleNotApproved):
        catalog.resolve_enabled_set(["agent.home"])
    assert catalog.get_live_restrictions("role.dev", 1, "profile.home").permits_attempt is False

    event = catalog.approve_role("role.dev", 1, actor="user.owner", at=NOW, expected_events=0)
    assert (event.sequence, event.kind) == (1, "APPROVED")
    assert len(catalog.resolve_enabled_set(["agent.home"]).agents) == 1
    stored = catalog.get_role("role.dev", 1)
    assert stored is not None and stored.approval is not None
    assert (stored.approval.actor, stored.approval.approved_at) == ("user.owner", NOW)

    catalog.revoke_role_approval(
        "role.dev", 1, actor="user.owner", at=NOW + timedelta(hours=1), expected_events=1
    )
    with pytest.raises(RoleNotApproved):
        catalog.resolve_enabled_set(["agent.home"])
    restrictions = catalog.get_live_restrictions("role.dev", 1, "profile.home")
    assert restrictions.permits_attempt is False and restrictions.role_approval is None
    assert any("approval" in reason for reason in restrictions.reasons)

    catalog.approve_role(
        "role.dev", 1, actor="user.owner", at=NOW + timedelta(hours=2), expected_events=2
    )
    assert catalog.get_live_restrictions("role.dev", 1, "profile.home").permits_attempt is True


def test_approval_is_per_revision_and_cas_checked(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    catalog.put_role(role(), None)
    catalog.put_role(role(revision=2), 1)
    catalog.approve_role("role.dev", 1, actor="user.owner", at=NOW, expected_events=0)
    revision_two = catalog.get_role("role.dev", 2)
    assert revision_two is not None and revision_two.approval is None
    with pytest.raises(ProductCatalogConflict, match="stale"):
        catalog.approve_role("role.dev", 2, actor="user.owner", at=NOW, expected_events=1)
    with pytest.raises(ProductCatalogConflict, match="forbids"):
        catalog.approve_role("role.dev", 1, actor="user.owner", at=NOW, expected_events=1)
    with pytest.raises(ProductCatalogConflict, match="forbids"):
        catalog.revoke_role_approval("role.dev", 2, actor="user.owner", at=NOW, expected_events=0)
    with pytest.raises(ProductCatalogConflict, match="precedes"):
        catalog.revoke_role_approval(
            "role.dev", 1, actor="user.owner", at=NOW - timedelta(seconds=1), expected_events=1
        )
    with pytest.raises(CatalogReferenceError):
        catalog.approve_role("role.dev", 9, actor="user.owner", at=NOW, expected_events=0)
    with pytest.raises(ValueError):
        catalog.approve_role("role.dev", 2, actor="  ", at=NOW, expected_events=0)


def test_test_only_role_cannot_be_approved(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path, opt_in=True)
    catalog.put_role(role("role.fixture", status="TEST_ONLY"), None)
    with pytest.raises(CatalogReferenceError, match="PRODUCT"):
        catalog.approve_role("role.fixture", 1, actor="user.owner", at=NOW, expected_events=0)


def test_disabled_profile_blocks_enablement_and_is_a_live_restriction(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    live = catalog.get_live_restrictions("role.dev", 1, "profile.home")
    assert (live.profile_enabled, live.allow_credit_use, live.permits_attempt) == (
        True,
        False,
        True,
    )

    catalog.put_profile(profile(settings_revision=2, enabled=False, allow_credit_use=True), 1)
    live = catalog.get_live_restrictions("role.dev", 1, "profile.home")
    assert (live.profile_enabled, live.allow_credit_use, live.permits_attempt) == (
        False,
        True,
        False,
    )
    assert "profile is disabled" in live.reasons
    with pytest.raises(ProfileNotEnabled):
        catalog.resolve_enabled_set(["agent.home"])

    missing = catalog.get_live_restrictions("role.nothing", 1, "profile.none")
    assert missing.permits_attempt is False
    assert (missing.profile_present, missing.role_present) == (False, False)


def test_resolve_enabled_set_input_rules(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog, profiles=("profile.home", "profile.work"))
    resolved = catalog.resolve_enabled_set(["agent.work", "agent.home"])
    assert [item.agent.agent_id for item in resolved.agents] == ["agent.home", "agent.work"]
    assert [item.profile.profile_id for item in resolved.profiles] == [
        "profile.home",
        "profile.work",
    ]
    assert len(resolved.roles) == 1
    with pytest.raises(ValueError):
        catalog.resolve_enabled_set([])
    with pytest.raises(ValueError):
        catalog.resolve_enabled_set(["agent.home", "agent.home"])
    with pytest.raises(CatalogReferenceError):
        catalog.resolve_enabled_set(["agent.unknown"])


def test_two_role_revisions_of_one_role_cannot_be_enabled_together(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog, profiles=("profile.home", "profile.work"))
    catalog.put_role(role(revision=2), 1)
    catalog.approve_role("role.dev", 2, actor="user.owner", at=NOW, expected_events=0)
    catalog.put_agent(
        agent("agent.work", profile_id="profile.work", revision=2, role_revision=2), 1
    )
    with pytest.raises(ValueError, match="different revisions"):
        catalog.resolve_enabled_set(["agent.home", "agent.work"])


# Provenance rows are immutable at the database level


def test_triggers_block_updates_and_deletes_of_append_only_tables(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    path = tmp_path / "product-catalog.sqlite"
    for statement in (
        "UPDATE roles SET payload = '{}'",
        "DELETE FROM roles",
        "UPDATE role_events SET payload = '{}'",
        "DELETE FROM role_events",
    ):
        connection = sqlite3.connect(path)
        try:
            with pytest.raises(sqlite3.DatabaseError, match="immutable"):
                connection.execute(statement)
        finally:
            connection.close()


# Corruption and unavailability


def test_tampered_payloads_raise_corruption(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    seed_product(catalog)
    path = tmp_path / "product-catalog.sqlite"
    execute(path, "UPDATE profiles SET payload = '{\"nope\": 1}'")
    with pytest.raises(StorageCorruptionError):
        catalog.get_profile("profile.home")
    with pytest.raises(StorageCorruptionError):
        catalog.resolve_enabled_set(["agent.home"])

    # A payload for another key is corruption too.
    other = profile("profile.work").model_dump_json()
    execute(path, "UPDATE profiles SET payload = ?", other)
    with pytest.raises(StorageCorruptionError):
        catalog.get_profile("profile.home")


def test_inconsistent_approval_events_raise_corruption(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    catalog.put_role(role(), None)
    catalog.approve_role("role.dev", 1, actor="user.owner", at=NOW, expected_events=0)
    path = tmp_path / "product-catalog.sqlite"
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TRIGGER role_events_update")
        connection.execute(
            "UPDATE role_events SET payload = replace(payload, 'APPROVED', 'REVOKED')"
        )
        connection.commit()
    finally:
        connection.close()
    # The trigger set no longer matches, so a new open refuses the database ...
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductCatalog(path)
    # ... and an already open handle fails closed on read.
    with pytest.raises(StorageCorruptionError):
        catalog.get_role("role.dev", 1)


def test_busy_database_reports_unavailable(tmp_path: Path) -> None:
    catalog = SQLiteProductCatalog(tmp_path / "busy.sqlite", timeout=0.05)
    path = tmp_path / "busy.sqlite"
    holder = sqlite3.connect(path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(StorageUnavailable):
            catalog.put_profile(profile(), None)
    finally:
        holder.rollback()
        holder.close()


def test_invalid_arguments_are_rejected_before_sql(tmp_path: Path) -> None:
    catalog = open_catalog(tmp_path)
    with pytest.raises(ValueError):
        catalog.get_profile("Bad Id")
    with pytest.raises(ValueError):
        catalog.get_role("role.dev", 0)
    with pytest.raises(TypeError):
        catalog.put_profile("profile", None)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        catalog.put_profile(profile(), 0)
