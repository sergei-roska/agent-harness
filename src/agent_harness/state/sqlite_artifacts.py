"""Standalone SQLite persistence for immutable artifact bytes."""

from __future__ import annotations

import hashlib
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from agent_harness.contracts import ArtifactRecord
from agent_harness.state.artifacts import (
    _HARD_CONTENT_LIMIT,
    ArtifactContentConflict,
    ArtifactContentSizeError,
    ArtifactContentStore,
    _validate_artifact_record,
)
from agent_harness.state.interfaces import (
    SaveResult,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-artifact-content-store"
_FORMAT_VERSION = 1
_APPLICATION_ID = 1096111175
_TABLES = {"metadata", "artifact_contents"}
_METADATA_LIMIT = 16_384
_DDL = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "artifact_contents": (
        "CREATE TABLE artifact_contents (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "run_id TEXT NOT NULL, artifact_id TEXT NOT NULL, record_json TEXT NOT NULL "
        "CHECK(length(CAST(record_json AS BLOB)) <= 16384), content BLOB NOT NULL "
        "CHECK(typeof(content)='blob' AND length(content) <= 16777216), "
        "PRIMARY KEY(project_id, task_id, run_id, artifact_id))"
    ),
}


class SQLiteArtifactContentStore(ArtifactContentStore):
    """Persist artifact records and bytes in one owned SQLite database."""

    def __init__(
        self,
        path: Path,
        *,
        timeout: float = 1.0,
        max_content_bytes: int = 1_048_576,
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        if type(max_content_bytes) is not int or not 0 < max_content_bytes <= _HARD_CONTENT_LIMIT:
            raise ValueError("max_content_bytes must be an integer from 1 through 16777216")
        self._path = path.resolve()
        self._timeout = float(timeout)
        self._max_content_bytes = max_content_bytes
        self._initialize_or_validate()

    def save_artifact(self, record: ArtifactRecord, content: bytes) -> SaveResult:
        valid_record = _validate_artifact_record(record)
        if type(content) is not bytes:
            raise TypeError("content must be bytes")
        if len(content) > self._max_content_bytes:
            raise ValueError("content exceeds the configured write bound")
        if len(content) != valid_record.byte_count:
            raise ValueError("content length does not match artifact metadata")
        if hashlib.sha256(content).hexdigest() != valid_record.content_sha256:
            raise ValueError("content digest does not match artifact metadata")
        record_json = valid_record.model_dump_json()
        if len(record_json.encode("utf-8")) > _METADATA_LIMIT:
            raise ValueError("artifact metadata exceeds the storage format bound")
        with self._transaction() as connection:
            key = _key(valid_record)
            row = connection.execute(
                "SELECT length(CAST(record_json AS BLOB)), typeof(content), length(content) "
                "FROM artifact_contents "
                "WHERE project_id=? AND task_id=? AND run_id=? AND artifact_id=?",
                key,
            ).fetchone()
            if row is not None:
                stored_record, stored_content = self._load_row(connection, key, row)
                if stored_record != valid_record or stored_content != content:
                    raise ArtifactContentConflict("artifact identity already has different content")
                return SaveResult.UNCHANGED
            connection.execute(
                "INSERT INTO artifact_contents(project_id, task_id, run_id, artifact_id, "
                "record_json, content) VALUES (?, ?, ?, ?, ?, ?)",
                (*key, record_json, sqlite3.Binary(content)),
            )
        return SaveResult.CREATED

    def read_artifact(self, record: ArtifactRecord) -> bytes | None:
        valid_record = _validate_artifact_record(record)
        expected_json = valid_record.model_dump_json()
        if len(expected_json.encode("utf-8")) > _METADATA_LIMIT:
            raise ValueError("artifact metadata exceeds the storage format bound")
        key = _key(valid_record)
        with self._connection() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT length(CAST(record_json AS BLOB)), typeof(content), length(content) "
                "FROM artifact_contents "
                "WHERE project_id=? AND task_id=? AND run_id=? AND artifact_id=?",
                key,
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            stored_record, content = self._load_row(connection, key, row)
            connection.commit()
        if stored_record != valid_record:
            raise ArtifactContentConflict("artifact identity does not match stored metadata")
        if len(content) != valid_record.byte_count or hashlib.sha256(content).hexdigest() != (
            valid_record.content_sha256
        ):
            raise StorageCorruptionError("stored artifact bytes do not match stored metadata")
        return content

    def _load_row(
        self,
        connection: sqlite3.Connection,
        key: tuple[str, str, str, str],
        row: tuple[object, ...],
    ) -> tuple[ArtifactRecord, bytes]:
        metadata_length, storage_type, stored_length = row
        if (
            type(metadata_length) is not int
            or metadata_length < 0
            or metadata_length > _METADATA_LIMIT
        ):
            raise StorageCorruptionError("stored artifact metadata exceeds the format bound")
        if storage_type != "blob" or type(stored_length) is not int or stored_length < 0:
            raise StorageCorruptionError("stored artifact content has an invalid SQLite type")
        if stored_length > _HARD_CONTENT_LIMIT:
            raise StorageCorruptionError("stored artifact content exceeds the format ceiling")
        if stored_length > self._max_content_bytes:
            raise ArtifactContentSizeError(
                "stored artifact content exceeds the configured read bound"
            )
        metadata_row = connection.execute(
            "SELECT record_json FROM artifact_contents WHERE project_id=? AND task_id=? "
            "AND run_id=? AND artifact_id=?",
            key,
        ).fetchone()
        if metadata_row is None or not isinstance(metadata_row[0], str):
            raise StorageCorruptionError("stored artifact metadata is invalid")
        try:
            stored_record = ArtifactRecord.model_validate_json(metadata_row[0])
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored artifact metadata is invalid") from error
        if _key(stored_record) != key:
            raise StorageCorruptionError("stored artifact metadata does not match its key")
        blob = connection.execute(
            "SELECT content FROM artifact_contents WHERE project_id=? AND task_id=? "
            "AND run_id=? AND artifact_id=?",
            key,
        ).fetchone()
        if blob is None or type(blob[0]) is not bytes or len(blob[0]) != stored_length:
            raise StorageCorruptionError("stored artifact content changed during bounded read")
        if stored_record.byte_count != stored_length:
            raise StorageCorruptionError("stored artifact byte count does not match its content")
        if stored_record.locator != f"harness-artifact:sha256:{stored_record.content_sha256}":
            raise StorageCorruptionError("stored artifact locator does not match its digest")
        if hashlib.sha256(blob[0]).hexdigest() != stored_record.content_sha256:
            raise StorageCorruptionError("stored artifact digest does not match its content")
        return stored_record, blob[0]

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
                if app_id == _APPLICATION_ID and version == _FORMAT_VERSION:
                    self._validate_schema(connection, tables, objects)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                for table in ("metadata", "artifact_contents"):
                    connection.execute(_DDL[table])
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")
                connection.commit()
            except Exception as error:
                if connection.in_transaction:
                    connection.rollback()
                if isinstance(error, sqlite3.OperationalError):
                    self._raise_database_error(error)
                if isinstance(error, sqlite3.DatabaseError):
                    raise StorageCorruptionError(
                        "could not initialize artifact database"
                    ) from error
                raise

    @staticmethod
    def _validate_schema(
        connection: sqlite3.Connection, tables: set[str], objects: set[tuple[str, str]]
    ) -> None:
        if tables != _TABLES or objects != {("table", table) for table in _TABLES}:
            raise UnsupportedStorageFormat("database schema has unexpected objects")
        for table, ddl in _DDL.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if row is None or " ".join(row[0].split()).upper() != ddl.upper():
                raise UnsupportedStorageFormat("database table constraints are unsupported")
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat("database format metadata is unsupported")

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate and (
                connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION
            ):
                raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("artifact database operation failed") from error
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

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        error_code = getattr(error, "sqlite_errorcode", None)
        if (error_code is not None and error_code & 0xFF == sqlite3.SQLITE_FULL) or (
            message.strip() == "database or disk is full"
        ):
            raise StorageUnavailable("artifact database is busy or unavailable") from error
        if "not a database" in message:
            raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
        if any(
            part in message
            for part in (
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
            raise StorageUnavailable("artifact database is busy or unavailable") from error
        raise StorageCorruptionError("artifact database operation failed") from error


def _key(record: ArtifactRecord) -> tuple[str, str, str, str]:
    return (
        record.scope.project_id,
        record.scope.task_id,
        record.scope.run_id,
        record.artifact_id,
    )


__all__ = [
    "SQLiteArtifactContentStore",
]
