"""SQLite implementation of the product catalog in its own database file."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TypeVar
from urllib.parse import quote

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.state.interfaces import (
    SaveResult,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_catalog import (
    ApprovalKind,
    CatalogAgent,
    CatalogProfile,
    CatalogReferenceError,
    CatalogRole,
    DefinitionTestOnlyRefused,
    LiveRestrictions,
    ProductCatalogConflict,
    ProfileNotEnabled,
    ProjectRepositoryRecord,
    ProjectRunnerLimits,
    ProvenanceClaimInvalid,
    ResolvedCatalogSet,
    RoleApproval,
    RoleApprovalEvent,
    RoleNotApproved,
    SnapshotProvenance,
    StoredRole,
)

_FORMAT_ID = "agent-harness-product-catalog"
_FORMAT_APPLICATION_ID = 1096111184
_FORMAT_VERSION = 1
_OPAQUE_ID = TypeAdapter(OpaqueId)
_M = TypeVar("_M")
_H = TypeVar("_H", CatalogProfile, ProjectRepositoryRecord, ProjectRunnerLimits)
_SCHEMA = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "profiles": (
        "CREATE TABLE profiles (profile_id TEXT PRIMARY KEY, settings_revision INTEGER NOT NULL "
        "CHECK(settings_revision > 0), payload TEXT NOT NULL)"
    ),
    "roles": (
        "CREATE TABLE roles (role_id TEXT NOT NULL, revision INTEGER NOT NULL "
        "CHECK(revision > 0), payload TEXT NOT NULL, PRIMARY KEY(role_id, revision))"
    ),
    "role_events": (
        "CREATE TABLE role_events (role_id TEXT NOT NULL, role_revision INTEGER NOT NULL, "
        "sequence INTEGER NOT NULL CHECK(sequence > 0), payload TEXT NOT NULL, "
        "PRIMARY KEY(role_id, role_revision, sequence), "
        "FOREIGN KEY(role_id, role_revision) REFERENCES roles(role_id, revision))"
    ),
    "agents": (
        "CREATE TABLE agents (agent_id TEXT PRIMARY KEY, revision INTEGER NOT NULL "
        "CHECK(revision > 0), role_id TEXT NOT NULL, role_revision INTEGER NOT NULL, "
        "profile_id TEXT NOT NULL REFERENCES profiles(profile_id), payload TEXT NOT NULL, "
        "UNIQUE(role_id, role_revision, profile_id), "
        "FOREIGN KEY(role_id, role_revision) REFERENCES roles(role_id, revision))"
    ),
    "repositories": (
        "CREATE TABLE repositories (project_id TEXT PRIMARY KEY, settings_revision INTEGER "
        "NOT NULL CHECK(settings_revision > 0), payload TEXT NOT NULL)"
    ),
    "runner_limits": (
        "CREATE TABLE runner_limits (project_id TEXT PRIMARY KEY, settings_revision INTEGER "
        "NOT NULL CHECK(settings_revision > 0), payload TEXT NOT NULL)"
    ),
    "provenance": (
        "CREATE TABLE provenance (project_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, "
        "payload TEXT NOT NULL, PRIMARY KEY(project_id, snapshot_id))"
    ),
}
_APPEND_ONLY = ("roles", "role_events", "provenance")
_TRIGGERS = {
    f"{table}_{kind}": (
        f"CREATE TRIGGER {table}_{kind} BEFORE {kind.upper()} ON {table} "
        "BEGIN SELECT RAISE(ABORT, 'product catalog record is immutable'); END"
    )
    for table in _APPEND_ONLY
    for kind in ("update", "delete")
}
_OBJECTS = {("table", name): ddl for name, ddl in _SCHEMA.items()} | {
    ("trigger", name): ddl for name, ddl in _TRIGGERS.items()
}


def _normalized(sql: str) -> str:
    return " ".join(sql.split()).upper()


class SQLiteProductCatalog:
    """Persist the product catalog in one caller-selected SQLite file.

    `test_only_opt_in` must be an explicit True to write or enable TEST_ONLY Roles and Agents;
    reads never require it. `existing_only` opens a current database without creating a missing
    path, for explicit operator access to provisioned roots.
    """

    def __init__(
        self,
        path: Path,
        *,
        test_only_opt_in: bool = False,
        timeout: float = 1.0,
        existing_only: bool = False,
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be an explicit pathlib.Path")
        if type(test_only_opt_in) is not bool:
            raise TypeError("test_only_opt_in must be a bool")
        if type(existing_only) is not bool:
            raise TypeError("existing_only must be a bool")
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        self._path = path.resolve()
        self._timeout = float(timeout)
        self._opt_in = test_only_opt_in
        self._existing_only = existing_only
        self._initialize_or_validate()

    @property
    def test_only_opt_in(self) -> bool:
        return self._opt_in

    # Profiles, repositories and limits: head records with a CAS settings revision.

    def put_profile(
        self, record: CatalogProfile, expected_settings_revision: int | None
    ) -> SaveResult:
        self._require_type(record, CatalogProfile)
        self._validate_optional_revision(expected_settings_revision)
        if record.retired and record.enabled:
            raise ProductCatalogConflict("a retired profile must remain disabled")

        def check(stored: CatalogProfile | None) -> None:
            if stored is None:
                return
            if stored.retired and (not record.retired or record.enabled):
                raise ProductCatalogConflict("a retired profile cannot be restored or enabled")
            if record.profile.revision < stored.profile.revision:
                raise ProductCatalogConflict("profile definition revision cannot decrease")
            if record.profile.revision == stored.profile.revision and (
                record.profile != stored.profile
            ):
                raise ProductCatalogConflict("profile definition changed without a new revision")
            if record.profile.provider_id != stored.profile.provider_id:
                raise ProductCatalogConflict("profile provider cannot change")

        with self._transaction() as connection:
            return self._put_head(
                connection,
                "profiles",
                "profile_id",
                record.profile.profile_id,
                record,
                expected_settings_revision,
                self._decode_profile,
                check,
            )

    def get_profile(self, profile_id: str) -> CatalogProfile | None:
        self._validate_id(profile_id)
        with self._read() as connection:
            return self._load_profile(connection, profile_id)

    def list_profiles(self) -> tuple[CatalogProfile, ...]:
        with self._read() as connection:
            rows = connection.execute("SELECT profile_id FROM profiles ORDER BY profile_id")
            ids = [self._database_id(row[0]) for row in rows.fetchall()]
            profiles = []
            for profile_id in ids:
                profile = self._load_profile(connection, profile_id)
                if profile is None:
                    raise StorageCorruptionError("profile row disappeared")
                profiles.append(profile)
        return tuple(profiles)

    def put_repository(
        self, record: ProjectRepositoryRecord, expected_settings_revision: int | None
    ) -> SaveResult:
        self._require_type(record, ProjectRepositoryRecord)
        self._validate_optional_revision(expected_settings_revision)
        with self._transaction() as connection:
            return self._put_head(
                connection,
                "repositories",
                "project_id",
                record.project_id,
                record,
                expected_settings_revision,
                self._decode_repository,
                None,
            )

    def get_repository(self, project_id: str) -> ProjectRepositoryRecord | None:
        self._validate_id(project_id)
        with self._read() as connection:
            row = self._head_row(connection, "repositories", "project_id", project_id)
        return None if row is None else self._decode_repository(row[0], project_id, row[1])

    def put_limits(
        self, record: ProjectRunnerLimits, expected_settings_revision: int | None
    ) -> SaveResult:
        self._require_type(record, ProjectRunnerLimits)
        self._validate_optional_revision(expected_settings_revision)
        if record.settings_revision < 1:
            raise ValueError("stored limits need settings_revision of at least 1")
        with self._transaction() as connection:
            return self._put_head(
                connection,
                "runner_limits",
                "project_id",
                record.project_id,
                record,
                expected_settings_revision,
                self._decode_limits,
                None,
            )

    def get_limits(self, project_id: str) -> ProjectRunnerLimits:
        """Stored limits, or the defaults (settings_revision 0) when none are stored."""
        self._validate_id(project_id)
        with self._read() as connection:
            row = self._head_row(connection, "runner_limits", "project_id", project_id)
        if row is None:
            return ProjectRunnerLimits(project_id=project_id)
        return self._decode_limits(row[0], project_id, row[1])

    # Roles, approval facts and Agents.

    def put_role(self, role: CatalogRole, expected_previous_revision: int | None) -> SaveResult:
        self._require_type(role, CatalogRole)
        self._validate_optional_revision(expected_previous_revision)
        self._require_opt_in_for(role.status, role.role.role_id)
        role_id = role.role.role_id
        revision = role.role.revision
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT payload FROM roles WHERE role_id = ? AND revision = ?",
                (role_id, revision),
            ).fetchone()
            if existing is not None:
                if self._decode_role(existing[0], role_id, revision) == role:
                    return SaveResult.UNCHANGED
                raise ProductCatalogConflict("Role revision key already contains different data")
            head = connection.execute(
                "SELECT MAX(revision) FROM roles WHERE role_id = ?", (role_id,)
            ).fetchone()[0]
            if head is None:
                if expected_previous_revision is not None or revision != 1:
                    raise ProductCatalogConflict("new Role must start at revision 1")
            elif expected_previous_revision != head or revision != head + 1:
                raise ProductCatalogConflict("expected Role revision is stale or nonconsecutive")
            connection.execute(
                "INSERT INTO roles(role_id, revision, payload) VALUES (?, ?, ?)",
                (role_id, revision, role.model_dump_json()),
            )
        return SaveResult.CREATED

    def get_role(self, role_id: str, revision: int) -> StoredRole | None:
        self._validate_id(role_id)
        self._validate_revision(revision)
        with self._read() as connection:
            return self._load_role(connection, role_id, revision)

    def list_roles(self) -> tuple[StoredRole, ...]:
        with self._read() as connection:
            keys = connection.execute(
                "SELECT role_id, revision FROM roles ORDER BY role_id, revision"
            ).fetchall()
            roles = []
            for role_id, revision in keys:
                role = self._load_role(
                    connection, self._database_id(role_id), self._positive_int(revision)
                )
                if role is None:
                    raise StorageCorruptionError("Role row disappeared")
                roles.append(role)
        return tuple(roles)

    def approve_role(
        self, role_id: str, role_revision: int, *, actor: str, at: datetime, expected_events: int
    ) -> RoleApprovalEvent:
        return self._record_approval("APPROVED", role_id, role_revision, actor, at, expected_events)

    def revoke_role_approval(
        self, role_id: str, role_revision: int, *, actor: str, at: datetime, expected_events: int
    ) -> RoleApprovalEvent:
        return self._record_approval("REVOKED", role_id, role_revision, actor, at, expected_events)

    def _record_approval(
        self,
        kind: ApprovalKind,
        role_id: str,
        role_revision: int,
        actor: str,
        at: datetime,
        expected_events: int,
    ) -> RoleApprovalEvent:
        self._validate_id(role_id)
        self._validate_revision(role_revision)
        if type(expected_events) is not int or expected_events < 0:
            raise ValueError("expected_events must be a non-negative integer")
        with self._transaction() as connection:
            stored = self._load_role(connection, role_id, role_revision)
            if stored is None:
                raise CatalogReferenceError("Role revision is not stored")
            if stored.definition.status != "PRODUCT":
                raise CatalogReferenceError("only a PRODUCT Role revision can be approved")
            if stored.approval_event_count != expected_events:
                raise ProductCatalogConflict("expected approval event count is stale")
            approved = stored.approval is not None
            if (kind == "APPROVED") == approved:
                raise ProductCatalogConflict(f"Role revision approval state forbids {kind}")
            event = RoleApprovalEvent(
                role_id=role_id,
                role_revision=role_revision,
                sequence=expected_events + 1,
                kind=kind,
                actor=actor,
                at=at,
            )
            if expected_events:
                last = self._load_events(connection, role_id, role_revision)[-1]
                if event.at < last.at:
                    raise ProductCatalogConflict("approval event precedes the previous event")
            connection.execute(
                "INSERT INTO role_events(role_id, role_revision, sequence, payload) "
                "VALUES (?, ?, ?, ?)",
                (role_id, role_revision, event.sequence, event.model_dump_json()),
            )
        return event

    def put_agent(self, agent: CatalogAgent, expected_previous_revision: int | None) -> SaveResult:
        self._require_type(agent, CatalogAgent)
        self._validate_optional_revision(expected_previous_revision)
        definition = agent.agent
        self._require_opt_in_for(agent.status, definition.agent_id)
        with self._transaction() as connection:
            role = self._load_role(connection, definition.role_id, definition.role_revision)
            if role is None:
                raise CatalogReferenceError("Agent Role revision is not stored")
            if agent.status == "PRODUCT" and role.definition.status != "PRODUCT":
                raise CatalogReferenceError("a PRODUCT Agent needs a PRODUCT Role revision")
            profile = self._load_profile(connection, definition.profile_id)
            if profile is None:
                raise CatalogReferenceError("Agent profile is not stored")
            if profile.profile.provider_id != definition.provider_id:
                raise CatalogReferenceError("Agent and profile provider_id values must match")
            other = connection.execute(
                "SELECT agent_id FROM agents WHERE role_id = ? AND role_revision = ? "
                "AND profile_id = ? AND agent_id != ?",
                (
                    definition.role_id,
                    definition.role_revision,
                    definition.profile_id,
                    definition.agent_id,
                ),
            ).fetchone()
            if other is not None:
                raise ProductCatalogConflict("one Agent per Role revision and profile")
            row = connection.execute(
                "SELECT revision, payload FROM agents WHERE agent_id = ?", (definition.agent_id,)
            ).fetchone()
            if row is None:
                if expected_previous_revision is not None or definition.revision != 1:
                    raise ProductCatalogConflict("new Agent must start at revision 1")
            else:
                stored = self._decode_agent(row[1], definition.agent_id, row[0])
                if stored == agent:
                    return SaveResult.UNCHANGED
                if (
                    expected_previous_revision != stored.agent.revision
                    or definition.revision != stored.agent.revision + 1
                ):
                    raise ProductCatalogConflict(
                        "expected Agent revision is stale or nonconsecutive"
                    )
            connection.execute(
                "INSERT INTO agents(agent_id, revision, role_id, role_revision, profile_id, "
                "payload) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(agent_id) DO UPDATE SET "
                "revision = excluded.revision, role_id = excluded.role_id, "
                "role_revision = excluded.role_revision, profile_id = excluded.profile_id, "
                "payload = excluded.payload",
                (
                    definition.agent_id,
                    definition.revision,
                    definition.role_id,
                    definition.role_revision,
                    definition.profile_id,
                    agent.model_dump_json(),
                ),
            )
        return SaveResult.CREATED

    def get_agent(self, agent_id: str) -> CatalogAgent | None:
        self._validate_id(agent_id)
        with self._read() as connection:
            return self._load_agent(connection, agent_id)

    def list_agents(self) -> tuple[CatalogAgent, ...]:
        with self._read() as connection:
            ids = [
                self._database_id(row[0])
                for row in connection.execute(
                    "SELECT agent_id FROM agents ORDER BY agent_id"
                ).fetchall()
            ]
            agents = []
            for agent_id in ids:
                agent = self._load_agent(connection, agent_id)
                if agent is None:
                    raise StorageCorruptionError("Agent row disappeared")
                agents.append(agent)
        return tuple(agents)

    # Consistent reads for the snapshot builder and the runner.

    def resolve_enabled_set(self, agent_ids: Sequence[str]) -> ResolvedCatalogSet:
        """Read Agents with their Roles and profiles, refusing what cannot be enabled."""
        ids = tuple(agent_ids)
        if not ids:
            raise ValueError("at least one Agent is required")
        for agent_id in ids:
            self._validate_id(agent_id)
        if len(set(ids)) != len(ids):
            raise ValueError("agent_ids must be unique")
        roles: dict[str, StoredRole] = {}
        agents: list[CatalogAgent] = []
        profiles: dict[str, CatalogProfile] = {}
        with self._read() as connection:
            for agent_id in sorted(ids):
                agent = self._load_agent(connection, agent_id)
                if agent is None:
                    raise CatalogReferenceError("Agent is not in the catalog")
                definition = agent.agent
                role = self._load_role(connection, definition.role_id, definition.role_revision)
                profile = self._load_profile(connection, definition.profile_id)
                if role is None or profile is None:
                    raise StorageCorruptionError("Agent references a missing Role or profile")
                if agent.status == "TEST_ONLY" or role.definition.status == "TEST_ONLY":
                    self._require_opt_in_for("TEST_ONLY", agent_id)
                if agent.status == "PRODUCT" and role.definition.status != "PRODUCT":
                    raise StorageCorruptionError("PRODUCT Agent references a TEST_ONLY Role")
                if role.definition.status == "PRODUCT" and role.approval is None:
                    raise RoleNotApproved("Role revision is not approved")
                if not profile.enabled:
                    raise ProfileNotEnabled("account profile is not enabled")
                known = roles.get(definition.role_id)
                if known is not None and known.definition.role.revision != definition.role_revision:
                    raise ValueError("Agents reference different revisions of one Role")
                roles[definition.role_id] = role
                profiles[definition.profile_id] = profile
                agents.append(agent)
        return ResolvedCatalogSet(
            roles=tuple(roles[key] for key in sorted(roles)),
            agents=tuple(agents),
            profiles=tuple(profiles[key] for key in sorted(profiles)),
        )

    def get_live_restrictions(
        self, role_id: str, role_revision: int, profile_id: str
    ) -> LiveRestrictions:
        """Current restrictions for one Role revision and profile, from one consistent read."""
        self._validate_id(role_id)
        self._validate_revision(role_revision)
        self._validate_id(profile_id)
        with self._read() as connection:
            role = self._load_role(connection, role_id, role_revision)
            profile = self._load_profile(connection, profile_id)
        reasons: list[str] = []
        if profile is None:
            reasons.append("profile is not in the catalog")
        elif not profile.enabled:
            reasons.append("profile is disabled")
        role_ok = False
        if role is None:
            reasons.append("Role revision is not in the catalog")
        elif role.definition.status == "PRODUCT":
            role_ok = role.approval is not None
            if not role_ok:
                reasons.append("Role revision approval is missing or revoked")
        else:
            role_ok = self._opt_in
            if not role_ok:
                reasons.append("TEST_ONLY Role revision without the catalog test opt-in")
        return LiveRestrictions(
            role_id=role_id,
            role_revision=role_revision,
            profile_id=profile_id,
            profile_present=profile is not None,
            profile_enabled=profile is not None and profile.enabled,
            allow_credit_use=profile is not None and profile.allow_credit_use,
            role_present=role is not None,
            role_status=None if role is None else role.definition.status,
            role_approval=None if role is None else role.approval,
            test_only_opt_in=self._opt_in,
            permits_attempt=profile is not None and profile.enabled and role_ok,
            reasons=tuple(reasons),
        )

    # Snapshot provenance: insert-only, keyed by (project_id, snapshot_id).

    def put_provenance(self, provenance: SnapshotProvenance) -> SaveResult:
        self._require_type(provenance, SnapshotProvenance)
        if provenance.test_only:
            self._require_opt_in_for("TEST_ONLY", provenance.snapshot_id)
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM provenance WHERE project_id = ? AND snapshot_id = ?",
                (provenance.project_id, provenance.snapshot_id),
            ).fetchone()
            if row is not None:
                stored = self._decode_provenance(
                    row[0], provenance.project_id, provenance.snapshot_id
                )
                if stored == provenance:
                    return SaveResult.UNCHANGED
                raise ProductCatalogConflict("snapshot provenance key already holds different data")
            self._verify_claims(connection, provenance)
            connection.execute(
                "INSERT INTO provenance(project_id, snapshot_id, payload) VALUES (?, ?, ?)",
                (provenance.project_id, provenance.snapshot_id, provenance.model_dump_json()),
            )
        return SaveResult.CREATED

    def verify_provenance(self, provenance: SnapshotProvenance) -> None:
        """Raise ProvenanceClaimInvalid unless the catalog holds every claimed fact."""
        self._require_type(provenance, SnapshotProvenance)
        with self._read() as connection:
            self._verify_claims(connection, provenance)

    def _verify_claims(
        self, connection: sqlite3.Connection, provenance: SnapshotProvenance
    ) -> None:
        """Check each Role entry against its immutable row and approval event.

        An Agent entry is checked against the stored Agent only while that revision is still the
        head; an older revision is not kept and cannot be re-verified.
        """
        for entry in provenance.roles:
            stored = self._load_role(connection, entry.role_id, entry.role_revision)
            if stored is None or stored.definition.status != entry.status:
                raise ProvenanceClaimInvalid("provenance Role differs from the stored revision")
            approval = entry.approval
            if approval is None:
                continue
            events = self._load_events(connection, entry.role_id, entry.role_revision)
            if approval.sequence > len(events):
                raise ProvenanceClaimInvalid("provenance approval is not a stored event")
            event = events[approval.sequence - 1]
            if (
                event.kind != "APPROVED"
                or event.actor != approval.actor
                or event.at != approval.approved_at
            ):
                raise ProvenanceClaimInvalid("provenance approval differs from the stored event")
        for agent_entry in provenance.agents:
            agent = self._load_agent(connection, agent_entry.agent_id)
            if agent is None or agent.agent.revision < agent_entry.agent_revision:
                raise ProvenanceClaimInvalid("provenance Agent is not stored at that revision")
            if agent.agent.revision == agent_entry.agent_revision and (
                agent.status != agent_entry.status
                or agent.agent.role_id != agent_entry.role_id
                or agent.agent.role_revision != agent_entry.role_revision
                or agent.agent.profile_id != agent_entry.profile_id
            ):
                raise ProvenanceClaimInvalid("provenance Agent differs from the stored Agent")

    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
        self._validate_id(project_id)
        self._validate_id(snapshot_id)
        with self._read() as connection:
            row = connection.execute(
                "SELECT payload FROM provenance WHERE project_id = ? AND snapshot_id = ?",
                (project_id, snapshot_id),
            ).fetchone()
        return None if row is None else self._decode_provenance(row[0], project_id, snapshot_id)

    # Generic head-record write.

    def _put_head(
        self,
        connection: sqlite3.Connection,
        table: str,
        key_column: str,
        key: str,
        record: _H,
        expected: int | None,
        decode: Callable[[object, str, int], _H],
        check: Callable[[_H | None], None] | None,
    ) -> SaveResult:
        row = self._head_row(connection, table, key_column, key)
        if row is None:
            if expected is not None or record.settings_revision != 1:
                raise ProductCatalogConflict("new record must start at settings revision 1")
            stored = None
        else:
            stored = decode(row[0], key, row[1])
            if stored == record:
                return SaveResult.UNCHANGED
            if expected != row[1] or record.settings_revision != row[1] + 1:
                raise ProductCatalogConflict(
                    "expected settings revision is stale or nonconsecutive"
                )
        if check is not None:
            check(stored)
        payload = record.model_dump_json()
        if isinstance(record, CatalogProfile) and not record.retired:
            payload = record.model_dump_json(exclude={"retired"})
        connection.execute(
            f"INSERT INTO {table}({key_column}, settings_revision, payload) VALUES (?, ?, ?) "
            f"ON CONFLICT({key_column}) DO UPDATE SET "
            "settings_revision = excluded.settings_revision, payload = excluded.payload",
            (key, record.settings_revision, payload),
        )
        return SaveResult.CREATED

    def _head_row(
        self, connection: sqlite3.Connection, table: str, key_column: str, key: str
    ) -> tuple[str, int] | None:
        row = connection.execute(
            f"SELECT payload, settings_revision FROM {table} WHERE {key_column} = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        return row[0], self._positive_int(row[1])

    # Loaders and decoders. Decoders check the payload against its key columns.

    def _load_profile(
        self, connection: sqlite3.Connection, profile_id: str
    ) -> CatalogProfile | None:
        row = self._head_row(connection, "profiles", "profile_id", profile_id)
        return None if row is None else self._decode_profile(row[0], profile_id, row[1])

    def _load_role(
        self, connection: sqlite3.Connection, role_id: str, revision: int
    ) -> StoredRole | None:
        row = connection.execute(
            "SELECT payload FROM roles WHERE role_id = ? AND revision = ?", (role_id, revision)
        ).fetchone()
        if row is None:
            return None
        definition = self._decode_role(row[0], role_id, revision)
        events = self._load_events(connection, role_id, revision)
        approval: RoleApproval | None = None
        if events and events[-1].kind == "APPROVED":
            last = events[-1]
            approval = RoleApproval(
                role_id=role_id,
                role_revision=revision,
                sequence=last.sequence,
                actor=last.actor,
                approved_at=last.at,
            )
        try:
            return StoredRole(
                definition=definition, approval=approval, approval_event_count=len(events)
            )
        except ValidationError as error:
            raise StorageCorruptionError("stored approval facts are inconsistent") from error

    def _load_events(
        self, connection: sqlite3.Connection, role_id: str, revision: int
    ) -> list[RoleApprovalEvent]:
        rows = connection.execute(
            "SELECT sequence, payload FROM role_events WHERE role_id = ? AND role_revision = ? "
            "ORDER BY sequence",
            (role_id, revision),
        ).fetchall()
        events: list[RoleApprovalEvent] = []
        for index, (sequence, payload) in enumerate(rows, start=1):
            event = self._decode_model(RoleApprovalEvent, payload)
            if (
                self._positive_int(sequence) != index
                or event.sequence != index
                or event.role_id != role_id
                or event.role_revision != revision
                or (events and event.at < events[-1].at)
                or event.kind != ("APPROVED" if index % 2 else "REVOKED")
            ):
                raise StorageCorruptionError("stored approval events are inconsistent")
            events.append(event)
        return events

    def _load_agent(self, connection: sqlite3.Connection, agent_id: str) -> CatalogAgent | None:
        row = connection.execute(
            "SELECT revision, payload FROM agents WHERE agent_id = ?", (agent_id,)
        ).fetchone()
        return None if row is None else self._decode_agent(row[1], agent_id, row[0])

    def _decode_profile(self, payload: object, key: str, revision: int) -> CatalogProfile:
        record = self._decode_model(CatalogProfile, payload)
        if record.profile.profile_id != key or record.settings_revision != revision:
            raise StorageCorruptionError("stored profile payload does not match its key")
        return record

    def _decode_repository(
        self, payload: object, key: str, revision: int
    ) -> ProjectRepositoryRecord:
        record = self._decode_model(ProjectRepositoryRecord, payload)
        if record.project_id != key or record.settings_revision != revision:
            raise StorageCorruptionError("stored repository payload does not match its key")
        return record

    def _decode_limits(self, payload: object, key: str, revision: int) -> ProjectRunnerLimits:
        record = self._decode_model(ProjectRunnerLimits, payload)
        if record.project_id != key or record.settings_revision != revision:
            raise StorageCorruptionError("stored limits payload does not match its key")
        return record

    def _decode_role(self, payload: object, role_id: str, revision: int) -> CatalogRole:
        record = self._decode_model(CatalogRole, payload)
        if record.role.role_id != role_id or record.role.revision != revision:
            raise StorageCorruptionError("stored Role payload does not match its key")
        return record

    def _decode_agent(self, payload: object, agent_id: str, revision: object) -> CatalogAgent:
        record = self._decode_model(CatalogAgent, payload)
        if record.agent.agent_id != agent_id or record.agent.revision != revision:
            raise StorageCorruptionError("stored Agent payload does not match its key")
        return record

    def _decode_provenance(
        self, payload: object, project_id: str, snapshot_id: str
    ) -> SnapshotProvenance:
        record = self._decode_model(SnapshotProvenance, payload)
        if record.project_id != project_id or record.snapshot_id != snapshot_id:
            raise StorageCorruptionError("stored provenance payload does not match its key")
        return record

    @staticmethod
    def _decode_model(model: type[_M], payload: object) -> _M:
        if not isinstance(payload, str):
            raise StorageCorruptionError("stored payload is not text")
        try:
            return model.model_validate_json(payload)  # type: ignore[attr-defined, no-any-return]
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored catalog payload is invalid") from error

    def _require_opt_in_for(self, status: str, identity: str) -> None:
        if status == "TEST_ONLY" and not self._opt_in:
            raise DefinitionTestOnlyRefused(
                f"TEST_ONLY definition {identity} needs the catalog test opt-in"
            )

    @staticmethod
    def _require_type(value: object, expected: type) -> None:
        if not isinstance(value, expected):
            raise TypeError(f"value must be a {expected.__name__}")

    # Format identity, strict schema check and connections.

    def _initialize_or_validate(self) -> None:
        with self._connection(validate=False) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                objects = {
                    (row[0], row[1])
                    for row in connection.execute(
                        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                    )
                }
                if app_id == _FORMAT_APPLICATION_ID and version == _FORMAT_VERSION:
                    self._validate_existing_schema(connection, objects)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects or self._existing_only:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                for ddl in _SCHEMA.values():
                    connection.execute(ddl)
                for ddl in _TRIGGERS.values():
                    connection.execute(ddl)
                connection.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                connection.execute(f"PRAGMA application_id = {_FORMAT_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version = {_FORMAT_VERSION}")
                connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                if isinstance(error, sqlite3.OperationalError):
                    self._raise_database_error(error)
                if isinstance(error, sqlite3.DatabaseError):
                    if "not a database" in str(error).lower():
                        raise UnsupportedStorageFormat(
                            "file is not a supported SQLite database"
                        ) from error
                    raise StorageCorruptionError(
                        "could not initialize product catalog database"
                    ) from error
                raise

    @staticmethod
    def _validate_existing_schema(
        connection: sqlite3.Connection, objects: set[tuple[str, str]]
    ) -> None:
        if objects != set(_OBJECTS):
            raise UnsupportedStorageFormat("database schema has unexpected objects")
        try:
            for (kind, name), ddl in _OBJECTS.items():
                row = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
                ).fetchone()
                if (
                    row is None
                    or not isinstance(row[0], str)
                    or _normalized(row[0]) != _normalized(ddl)
                ):
                    raise UnsupportedStorageFormat("database table constraints are unsupported")
            metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
            if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
                raise UnsupportedStorageFormat("database format metadata is unsupported")
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("product catalog schema cannot be read") from error

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            if self._existing_only:
                uri_path = quote(str(self._path), safe="/")
                connection = sqlite3.connect(
                    f"file:{uri_path}?mode=rw",
                    uri=True,
                    timeout=self._timeout,
                    isolation_level=None,
                )
            else:
                connection = sqlite3.connect(
                    self._path, timeout=self._timeout, isolation_level=None
                )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {int(self._timeout * 1000)}")
            if validate:
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if app_id != _FORMAT_APPLICATION_ID or version != _FORMAT_VERSION:
                    raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("product catalog database operation failed") from error
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        """One read transaction, so multi-row reads see a single consistent state."""
        with self._connection() as connection:
            try:
                connection.execute("BEGIN")
                yield connection
            finally:
                if connection.in_transaction:
                    connection.rollback()

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        error_code = getattr(error, "sqlite_errorcode", None)
        if (error_code is not None and error_code & 0xFF == sqlite3.SQLITE_FULL) or (
            message.strip() == "database or disk is full"
        ):
            raise StorageUnavailable("product catalog database is busy or unavailable") from error
        if "not a database" in message:
            raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
        if any(
            marker in message
            for marker in (
                "locked",
                "busy",
                "timeout",
                "unable to open",
                "readonly",
                "read-only",
                "permission denied",
                "disk i/o",
            )
        ):
            raise StorageUnavailable("product catalog database is busy or unavailable") from error
        raise StorageCorruptionError("product catalog database operation failed") from error

    @staticmethod
    def _validate_id(value: str) -> None:
        try:
            _OPAQUE_ID.validate_python(value, strict=True)
        except (ValidationError, TypeError) as error:
            raise ValueError("identifier is invalid") from error

    @staticmethod
    def _validate_revision(value: int) -> None:
        if type(value) is not int or value < 1:
            raise ValueError("revision must be a positive integer")

    @classmethod
    def _validate_optional_revision(cls, value: int | None) -> None:
        if value is not None:
            cls._validate_revision(value)

    @staticmethod
    def _positive_int(value: object) -> int:
        if type(value) is not int or value < 1:
            raise StorageCorruptionError("database contains an invalid revision")
        return value

    @staticmethod
    def _database_id(value: object) -> str:
        if not isinstance(value, str):
            raise StorageCorruptionError("database contains an invalid identifier")
        try:
            _OPAQUE_ID.validate_python(value, strict=True)
        except ValidationError as error:
            raise StorageCorruptionError("database contains an invalid identifier") from error
        return value
