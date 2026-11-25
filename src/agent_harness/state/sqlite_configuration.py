"""SQLite implementation of immutable project and snapshot persistence."""

from __future__ import annotations

import math
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar
from urllib.parse import quote

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.common import OpaqueId
from agent_harness.state.interfaces import (
    ProjectRevisionConflict,
    ProjectRevisionMissing,
    SaveResult,
    SnapshotConflict,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-configuration-store"
_FORMAT_APPLICATION_ID = 0x41484353
_FORMAT_VERSION = 1
_OPAQUE_ID = TypeAdapter(OpaqueId)
_T = TypeVar("_T", ProjectDefinition, ConfigurationSnapshot)
_TABLES = {"metadata", "project_revisions", "project_heads", "snapshots"}
_SCHEMA = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "project_revisions": (
        "CREATE TABLE project_revisions (project_id TEXT NOT NULL, revision INTEGER NOT NULL "
        "CHECK(revision > 0), payload TEXT NOT NULL, PRIMARY KEY(project_id, revision))"
    ),
    "project_heads": (
        "CREATE TABLE project_heads (project_id TEXT PRIMARY KEY, revision INTEGER NOT NULL "
        "CHECK(revision > 0), FOREIGN KEY(project_id, revision) REFERENCES "
        "project_revisions(project_id, revision))"
    ),
    "snapshots": (
        "CREATE TABLE snapshots (project_id TEXT NOT NULL, snapshot_id TEXT NOT NULL, "
        "revision INTEGER NOT NULL CHECK(revision > 0), payload TEXT NOT NULL, "
        "PRIMARY KEY(project_id, snapshot_id), FOREIGN KEY(project_id, revision) REFERENCES "
        "project_revisions(project_id, revision))"
    ),
}


class SQLiteConfigurationStore:
    """Persist records or inspect an existing configuration database read-only."""

    def __init__(
        self,
        path: Path,
        *,
        timeout: float = 1.0,
        existing_only: bool = False,
        read_only: bool = False,
        expected_identity: tuple[int, int] | None = None,
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be an explicit pathlib.Path")
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        if type(existing_only) is not bool or type(read_only) is not bool:
            raise TypeError("existing_only and read_only must be bool values")
        if read_only and not existing_only:
            raise ValueError("read_only requires existing_only")
        if existing_only and (
            not path.is_absolute() or ".." in path.parts or path.resolve(strict=False) != path
        ):
            raise ValueError("existing-only path must be absolute and canonical")
        if expected_identity is not None and (
            type(expected_identity) is not tuple
            or len(expected_identity) != 2
            or any(type(item) is not int or item < 0 for item in expected_identity)
        ):
            raise ValueError("expected_identity must be a device/inode pair")
        self._path = path if existing_only else path.resolve()
        self._timeout = float(timeout)
        self._existing_only = existing_only
        self._read_only = read_only
        self._expected_identity = expected_identity
        if self._existing_only:
            self._check_existing_identity()
        if self._read_only:
            self._validate_read_only()
        else:
            self._initialize_or_validate()

    def save_project_revision(
        self, project: ProjectDefinition, expected_previous_revision: int | None
    ) -> SaveResult:
        if not isinstance(project, ProjectDefinition):
            raise TypeError("project must be a ProjectDefinition")
        self._validate_optional_revision(expected_previous_revision)
        project_id = project.project_id
        revision = project.config_revision
        payload = project.model_dump_json()
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                (project_id, revision),
            ).fetchone()
            if existing is not None:
                stored = self._decode_project(existing[0], project_id, revision)
                if stored == project:
                    return SaveResult.UNCHANGED
                raise ProjectRevisionConflict(
                    "project revision key already contains different data"
                )

            head_row = connection.execute(
                "SELECT revision FROM project_heads WHERE project_id = ?", (project_id,)
            ).fetchone()
            current = None if head_row is None else self._positive_database_int(head_row[0])
            if current is None:
                if expected_previous_revision is not None or revision != 1:
                    raise ProjectRevisionConflict("new project must start at revision 1")
            elif expected_previous_revision != current or revision != current + 1:
                raise ProjectRevisionConflict(
                    "expected project revision is stale or nonconsecutive"
                )

            connection.execute(
                "INSERT INTO project_revisions(project_id, revision, payload) VALUES (?, ?, ?)",
                (project_id, revision, payload),
            )
            connection.execute(
                "INSERT INTO project_heads(project_id, revision) VALUES (?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET revision = excluded.revision",
                (project_id, revision),
            )
        return SaveResult.CREATED

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None:
        self._validate_project_id(project_id)
        self._validate_revision(revision)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                (project_id, revision),
            ).fetchone()
        return None if row is None else self._decode_project(row[0], project_id, revision)

    def get_latest_project(self, project_id: str) -> ProjectDefinition | None:
        self._validate_project_id(project_id)
        with self._connection() as connection:
            head = connection.execute(
                "SELECT revision FROM project_heads WHERE project_id = ?", (project_id,)
            ).fetchone()
            if head is None:
                orphan = connection.execute(
                    "SELECT 1 FROM project_revisions WHERE project_id = ? LIMIT 1", (project_id,)
                ).fetchone()
                if orphan is not None:
                    raise StorageCorruptionError("project revisions exist without a project head")
                return None
            revision = self._positive_database_int(head[0])
            row = connection.execute(
                "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                (project_id, revision),
            ).fetchone()
        if row is None:
            raise StorageCorruptionError("project head references a missing revision")
        return self._decode_project(row[0], project_id, revision)

    def list_projects(self) -> tuple[ProjectDefinition, ...]:
        with self._connection() as connection:
            orphan = connection.execute(
                "SELECT project_id FROM project_revisions "
                "EXCEPT SELECT project_id FROM project_heads LIMIT 1"
            ).fetchone()
            if orphan is not None:
                raise StorageCorruptionError("project revisions exist without a project head")
            heads = connection.execute(
                "SELECT project_id, revision FROM project_heads ORDER BY project_id"
            ).fetchall()
            projects: list[ProjectDefinition] = []
            for project_id_value, revision_value in heads:
                project_id = self._database_id(project_id_value)
                revision = self._positive_database_int(revision_value)
                row = connection.execute(
                    "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                    (project_id, revision),
                ).fetchone()
                if row is None:
                    raise StorageCorruptionError("project head references a missing revision")
                projects.append(self._decode_project(row[0], project_id, revision))
        return tuple(projects)

    def save_snapshot(self, snapshot: ConfigurationSnapshot) -> SaveResult:
        if not isinstance(snapshot, ConfigurationSnapshot):
            raise TypeError("snapshot must be a ConfigurationSnapshot")
        project = snapshot.project
        project_id = project.project_id
        snapshot_id = snapshot.snapshot_id
        revision = project.config_revision
        payload = snapshot.model_dump_json()
        with self._transaction() as connection:
            project_row = connection.execute(
                "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                (project_id, revision),
            ).fetchone()
            if project_row is None:
                raise ProjectRevisionMissing("snapshot project revision is not stored")
            stored_project = self._decode_project(project_row[0], project_id, revision)
            if stored_project != project:
                raise ProjectRevisionConflict("snapshot project does not match stored revision")

            existing = connection.execute(
                "SELECT revision, payload FROM snapshots WHERE project_id = ? AND snapshot_id = ?",
                (project_id, snapshot_id),
            ).fetchone()
            if existing is not None:
                existing_revision = self._positive_database_int(existing[0])
                stored = self._decode_snapshot(
                    existing[1], project_id, snapshot_id, existing_revision
                )
                if stored == snapshot:
                    return SaveResult.UNCHANGED
                raise SnapshotConflict("snapshot key already contains different data")
            connection.execute(
                "INSERT INTO snapshots(project_id, snapshot_id, revision, payload) "
                "VALUES (?, ?, ?, ?)",
                (project_id, snapshot_id, revision, payload),
            )
        return SaveResult.CREATED

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None:
        self._validate_project_id(project_id)
        self._validate_project_id(snapshot_id)
        with self._connection() as connection:
            row = connection.execute(
                "SELECT revision, payload FROM snapshots WHERE project_id = ? AND snapshot_id = ?",
                (project_id, snapshot_id),
            ).fetchone()
            if row is None:
                return None
            revision = self._positive_database_int(row[0])
            project_row = connection.execute(
                "SELECT payload FROM project_revisions WHERE project_id = ? AND revision = ?",
                (project_id, revision),
            ).fetchone()
        if project_row is None:
            raise StorageCorruptionError("snapshot references a missing project revision")
        snapshot = self._decode_snapshot(row[1], project_id, snapshot_id, revision)
        project = self._decode_project(project_row[0], project_id, revision)
        if snapshot.project != project:
            raise StorageCorruptionError("snapshot project does not match its stored revision")
        return snapshot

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
                tables = {name for kind, name in objects if kind == "table"}

                if app_id == _FORMAT_APPLICATION_ID and version == _FORMAT_VERSION:
                    self._validate_existing_schema(connection, tables)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                if self._existing_only:
                    raise UnsupportedStorageFormat("configuration database is not initialized")

                connection.execute(_SCHEMA["metadata"])
                connection.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                connection.execute(_SCHEMA["project_revisions"])
                connection.execute(_SCHEMA["project_heads"])
                connection.execute(_SCHEMA["snapshots"])
                connection.execute(f"PRAGMA application_id = {_FORMAT_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version = {_FORMAT_VERSION}")
                connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                if isinstance(error, sqlite3.OperationalError):
                    self._raise_database_error(error)
                if isinstance(error, sqlite3.DatabaseError):
                    raise StorageCorruptionError(
                        "could not initialize configuration database"
                    ) from error
                raise

    def _validate_existing_schema(self, connection: sqlite3.Connection, tables: set[str]) -> None:
        if tables != _TABLES:
            raise UnsupportedStorageFormat("database schema has unexpected tables")
        objects = {
            (row[0], row[1])
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
        }
        if objects != {("table", table) for table in _TABLES}:
            raise UnsupportedStorageFormat("database schema has unexpected objects")
        expected_columns = {
            "metadata": ("key", "value"),
            "project_revisions": ("project_id", "revision", "payload"),
            "project_heads": ("project_id", "revision"),
            "snapshots": ("project_id", "snapshot_id", "revision", "payload"),
        }
        try:
            for table, expected in expected_columns.items():
                columns = tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
                if columns != expected:
                    raise UnsupportedStorageFormat("database schema columns are unsupported")
                ddl_row = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
                ).fetchone()
                if (
                    ddl_row is None
                    or " ".join(ddl_row[0].split()).upper() != _SCHEMA[table].upper()
                ):
                    raise UnsupportedStorageFormat("database table constraints are unsupported")
            metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
            if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
                raise UnsupportedStorageFormat("database format metadata is unsupported")
            if not self._has_composite_foreign_key(connection, "project_heads"):
                raise UnsupportedStorageFormat("database project head constraint is unsupported")
            if not self._has_composite_foreign_key(connection, "snapshots"):
                raise UnsupportedStorageFormat("database snapshot constraint is unsupported")
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("configuration database schema cannot be read") from error

    def _validate_read_only(self) -> None:
        with self._connection(validate=False) as connection:
            app_id = connection.execute("PRAGMA application_id").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if app_id != _FORMAT_APPLICATION_ID or version != _FORMAT_VERSION:
                raise UnsupportedStorageFormat("configuration database format is unsupported")
            objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            tables = {name for kind, name in objects if kind == "table"}
            self._validate_existing_schema(connection, tables)

    @staticmethod
    def _has_composite_foreign_key(connection: sqlite3.Connection, table: str) -> bool:
        rows = connection.execute(f"PRAGMA foreign_key_list({table})").fetchall()
        return any(
            row[2] == "project_revisions"
            and {(entry[3], entry[4]) for entry in rows if entry[0] == row[0]}
            == {("project_id", "project_id"), ("revision", "revision")}
            for row in rows
        )

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            if self._existing_only:
                self._check_existing_identity()
                mode = "ro" if self._read_only else "rw"
                uri_path = quote(str(self._path), safe="/")
                connection = sqlite3.connect(
                    f"file:{uri_path}?mode={mode}",
                    uri=True,
                    timeout=self._timeout,
                    isolation_level=None,
                )
                self._check_existing_identity()
            else:
                connection = sqlite3.connect(
                    self._path, timeout=self._timeout, isolation_level=None
                )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {int(self._timeout * 1000)}")
            if self._read_only:
                connection.execute("PRAGMA query_only = ON")
            if validate:
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if app_id != _FORMAT_APPLICATION_ID or version != _FORMAT_VERSION:
                    raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("configuration database operation failed") from error
        finally:
            if connection is not None:
                connection.close()

    def _check_existing_identity(self) -> None:
        try:
            info = self._path.lstat()
        except OSError as error:
            raise UnsupportedStorageFormat("configuration database is unavailable") from error
        if not stat.S_ISREG(info.st_mode):
            raise UnsupportedStorageFormat("configuration database path is unsafe")
        actual_identity = info.st_dev, info.st_ino
        if self._expected_identity is not None and actual_identity != self._expected_identity:
            raise UnsupportedStorageFormat("configuration database identity changed")
        if self._expected_identity is None:
            self._expected_identity = actual_identity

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

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        error_code = getattr(error, "sqlite_errorcode", None)
        if (error_code is not None and error_code & 0xFF == sqlite3.SQLITE_FULL) or (
            message.strip() == "database or disk is full"
        ):
            raise StorageUnavailable("configuration database is busy or unavailable") from error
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
            raise StorageUnavailable("configuration database is busy or unavailable") from error
        raise StorageCorruptionError("configuration database operation failed") from error

    @staticmethod
    def _validate_project_id(value: str) -> None:
        try:
            _OPAQUE_ID.validate_python(value, strict=True)
        except (ValidationError, TypeError) as error:
            raise ValueError("identifier is invalid") from error

    @classmethod
    def _validate_revision(cls, value: int) -> None:
        if type(value) is not int or value < 1:
            raise ValueError("revision must be a positive integer")

    @classmethod
    def _validate_optional_revision(cls, value: int | None) -> None:
        if value is not None:
            cls._validate_revision(value)

    @staticmethod
    def _positive_database_int(value: object) -> int:
        if type(value) is not int or value < 1:
            raise StorageCorruptionError("database contains an invalid revision")
        return value

    @classmethod
    def _database_id(cls, value: object) -> str:
        if not isinstance(value, str):
            raise StorageCorruptionError("database contains an invalid identifier")
        try:
            _OPAQUE_ID.validate_python(value, strict=True)
        except ValidationError as error:
            raise StorageCorruptionError("database contains an invalid identifier") from error
        return value

    @classmethod
    def _decode_project(cls, payload: object, project_id: str, revision: int) -> ProjectDefinition:
        project = cls._decode_model(ProjectDefinition, payload)
        if project.project_id != project_id or project.config_revision != revision:
            raise StorageCorruptionError("stored project payload does not match its key")
        return project

    @classmethod
    def _decode_snapshot(
        cls, payload: object, project_id: str, snapshot_id: str, revision: int
    ) -> ConfigurationSnapshot:
        snapshot = cls._decode_model(ConfigurationSnapshot, payload)
        if (
            snapshot.snapshot_id != snapshot_id
            or snapshot.project.project_id != project_id
            or snapshot.project.config_revision != revision
        ):
            raise StorageCorruptionError("stored snapshot payload does not match its key")
        return snapshot

    @staticmethod
    def _decode_model(model: type[_T], payload: object) -> _T:
        if not isinstance(payload, str):
            raise StorageCorruptionError("stored payload is not text")
        try:
            return model.model_validate_json(payload)
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored configuration payload is invalid") from error
