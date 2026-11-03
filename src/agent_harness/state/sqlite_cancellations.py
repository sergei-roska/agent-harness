"""Standalone SQLite store for immutable fixture cancellation requests."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.state.cancellations import (
    CancellationConflict,
    CancellationInvalidInput,
    CancellationStoreFull,
    FixtureCancellationCursor,
    FixtureCancellationPage,
    FixtureCancellationReceipt,
    FixtureCancellationRegistration,
    FixtureCancellationRequest,
    FixtureCancellationSummary,
    StoredFixtureCancellation,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-fixture-cancellations"
_APP_ID = 1096111183
_VERSION = 1
_MAX_SEQUENCE = 1024
_MAX_REQUEST = 2048
_MAX_RECEIPT = 4096
_ID = TypeAdapter(OpaqueId)
_TABLES = {"cancellation_metadata", "cancellation_head", "cancellations"}
_SCHEMA = {
    "cancellation_metadata": (
        "CREATE TABLE cancellation_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    ),
    "cancellation_head": (
        "CREATE TABLE cancellation_head (singleton INTEGER PRIMARY KEY, sequence INTEGER NOT NULL)"
    ),
    "cancellations": (
        "CREATE TABLE cancellations (sequence INTEGER PRIMARY KEY, "
        "submission_id TEXT NOT NULL UNIQUE, request_id TEXT NOT NULL UNIQUE, "
        "project_id TEXT NOT NULL, task_id TEXT NOT NULL, request_sha256 TEXT NOT NULL, "
        "request_json TEXT NOT NULL, receipt_json TEXT NOT NULL, index_sha256 TEXT NOT NULL)"
    ),
}
_COLUMNS = {
    "cancellation_metadata": ("key", "value"),
    "cancellation_head": ("singleton", "sequence"),
    "cancellations": (
        "sequence",
        "submission_id",
        "request_id",
        "project_id",
        "task_id",
        "request_sha256",
        "request_json",
        "receipt_json",
        "index_sha256",
    ),
}


def _canonical(model: object) -> str:
    return json.dumps(
        model.model_dump(mode="json", warnings=False),  # type: ignore[attr-defined]
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


class SQLiteFixtureCancellationStore:
    """Persist at most one immutable cancellation request per submission."""

    def __init__(self, path: Path, runtime_id: str, *, timeout: float = 0.05) -> None:
        if not isinstance(path, Path):
            raise CancellationInvalidInput("path must be an explicit Path")
        self._runtime_id = self._validate_id(runtime_id)
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise CancellationInvalidInput("timeout is outside the supported range")
        if not math.isfinite(timeout):
            raise CancellationInvalidInput("timeout is outside the supported range")
        self._path = path
        self._timeout = float(timeout)
        try:
            parent_is_directory = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable("cancellation database parent is unavailable") from error
        if not parent_is_directory:
            raise CancellationInvalidInput("database parent directory must already exist")
        self._initialize()

    def register(self, request: FixtureCancellationRequest) -> FixtureCancellationRegistration:
        normalized = self._validate_request(request)
        if normalized.runtime_id != self._runtime_id:
            raise CancellationConflict("cancellation Runtime does not match this store")
        request_json = _canonical(normalized)
        request_bytes = request_json.encode("ascii")
        if len(request_bytes) > _MAX_REQUEST:
            raise CancellationInvalidInput("cancellation request exceeds the store size limit")
        digest = hashlib.sha256(request_bytes).hexdigest()
        with self._transaction(write=True) as connection:
            head, _sequences = self._check_state(connection)
            existing_seq = connection.execute(
                "SELECT sequence FROM cancellations WHERE submission_id = ? LIMIT 1",
                (normalized.submission_id,),
            ).fetchone()
            if existing_seq is not None:
                existing = self._load_row(connection, self._db_int(existing_seq[0]))
                if existing.request.scope != normalized.scope:
                    raise CancellationConflict("cancellation scope differs from the retained one")
                return FixtureCancellationRegistration(stored=existing, created=False)
            taken = connection.execute(
                "SELECT sequence FROM cancellations WHERE request_id = ? LIMIT 1",
                (normalized.request_id,),
            ).fetchone()
            if taken is not None:
                self._load_row(connection, self._db_int(taken[0]))
                raise CancellationConflict("cancellation request identity is already used")
            if head >= _MAX_SEQUENCE:
                raise CancellationStoreFull("cancellation store has reached capacity")
            scope = normalized.scope
            receipt = FixtureCancellationReceipt(
                runtime_id=self._runtime_id,
                request_id=normalized.request_id,
                submission_id=normalized.submission_id,
                scope=scope,
                sequence=head + 1,
                request_sha256=digest,
                recorded_at=datetime.now(UTC),
            )
            stored = StoredFixtureCancellation(request=normalized, receipt=receipt)
            receipt_json = _canonical(receipt)
            if len(receipt_json.encode("ascii")) > _MAX_RECEIPT:
                raise CancellationInvalidInput("receipt exceeds the store size limit")
            index_sha256 = self._index_digest(
                head + 1,
                self._runtime_id,
                normalized.submission_id,
                normalized.request_id,
                scope.project_id,
                scope.task_id,
                digest,
            )
            connection.execute(
                "INSERT INTO cancellations(sequence, submission_id, request_id, project_id, "
                "task_id, request_sha256, request_json, receipt_json, index_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    head + 1,
                    normalized.submission_id,
                    normalized.request_id,
                    scope.project_id,
                    scope.task_id,
                    digest,
                    request_json,
                    receipt_json,
                    index_sha256,
                ),
            )
            connection.execute(
                "UPDATE cancellation_head SET sequence = ? WHERE singleton = 1", (head + 1,)
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("cancellation head could not be advanced")
            return FixtureCancellationRegistration(stored=stored, created=True)

    def get_request(self, submission_id: str) -> StoredFixtureCancellation | None:
        identifier = self._validate_id(submission_id)
        with self._transaction() as connection:
            self._check_state(connection)
            row = connection.execute(
                "SELECT sequence FROM cancellations WHERE submission_id = ? LIMIT 1",
                (identifier,),
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def list_requests(
        self, *, limit: int = 64, cursor: FixtureCancellationCursor | None = None
    ) -> FixtureCancellationPage:
        if type(limit) is not int or not 1 <= limit <= 64:
            raise CancellationInvalidInput("limit must be an integer from 1 through 64")
        normalized_cursor: FixtureCancellationCursor | None = None
        if cursor is not None:
            if not isinstance(cursor, FixtureCancellationCursor):
                raise CancellationInvalidInput("cursor is invalid")
            try:
                normalized_cursor = FixtureCancellationCursor.model_validate_json(
                    _canonical(cursor)
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise CancellationInvalidInput("cursor is invalid") from error
            if normalized_cursor.runtime_id != self._runtime_id:
                raise CancellationInvalidInput("cursor Runtime does not match this store")
        with self._transaction() as connection:
            head, sequences = self._check_state(connection)
            through = head if normalized_cursor is None else normalized_cursor.through_sequence
            after = 0 if normalized_cursor is None else normalized_cursor.after_sequence
            if through > head:
                raise CancellationInvalidInput("cursor watermark is ahead of the store")
            available = [seq for seq in sequences if after < seq <= through]
            chosen = available[:limit]
            summaries: list[FixtureCancellationSummary] = []
            for sequence in chosen:
                stored = self._load_row(connection, sequence)
                summaries.append(
                    FixtureCancellationSummary(
                        receipt=stored.receipt,
                        actor_ref=stored.request.actor_ref,
                        requested_at=stored.request.requested_at,
                    )
                )
            next_cursor = None
            if len(available) > len(chosen) and chosen:
                next_cursor = FixtureCancellationCursor(
                    runtime_id=self._runtime_id,
                    after_sequence=chosen[-1],
                    through_sequence=through,
                )
            return FixtureCancellationPage(
                runtime_id=self._runtime_id,
                summaries=tuple(summaries),
                through_sequence=through,
                next_cursor=next_cursor,
            )

    def _initialize(self) -> None:
        with self._connection(validate=False) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                app, version = self._header(connection)
                objects = self._objects(connection)
                if app == _APP_ID and version == _VERSION:
                    self._validate_schema(connection)
                    self._validate_metadata(connection)
                    runtime = self._metadata(connection, "runtime_id")
                    if runtime != self._runtime_id:
                        raise CancellationConflict("store belongs to another Runtime")
                    connection.rollback()
                    return
                page_count = connection.execute("PRAGMA page_count").fetchone()[0]
                free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
                if app != 0 or version != 0 or objects or page_count > 1 or free_pages != 0:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                connection.execute(_SCHEMA["cancellation_metadata"])
                connection.executemany(
                    "INSERT INTO cancellation_metadata(key, value) VALUES (?, ?)",
                    (
                        ("format_id", _FORMAT_ID),
                        ("format_version", str(_VERSION)),
                        ("runtime_id", self._runtime_id),
                    ),
                )
                connection.execute(_SCHEMA["cancellation_head"])
                connection.execute(
                    "INSERT INTO cancellation_head(singleton, sequence) VALUES (1, 0)"
                )
                connection.execute(_SCHEMA["cancellations"])
                connection.execute(f"PRAGMA application_id = {_APP_ID}")
                connection.execute(f"PRAGMA user_version = {_VERSION}")
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _validate_schema(self, connection: sqlite3.Connection) -> None:
        objects = self._objects(connection)
        if objects != {("table", name) for name in _TABLES}:
            raise UnsupportedStorageFormat("database schema has unexpected objects")
        for table, expected in _COLUMNS.items():
            ddl_size = connection.execute(
                "SELECT typeof(sql), length(CAST(sql AS BLOB)) FROM sqlite_master "
                "WHERE type='table' AND name=? LIMIT 1",
                (table,),
            ).fetchone()
            if ddl_size is None or ddl_size[0] != "text" or ddl_size[1] > 1024:
                raise UnsupportedStorageFormat("database table constraints are unsupported")
            ddl = connection.execute(
                "SELECT CASE WHEN length(CAST(sql AS BLOB)) <= 1024 THEN sql END "
                "FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
                (table,),
            ).fetchone()
            if (
                ddl is None
                or ddl[0] is None
                or " ".join(ddl[0].split()).upper() != _SCHEMA[table].upper()
            ):
                raise UnsupportedStorageFormat("database table constraints are unsupported")
            columns = tuple(
                row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchmany(10)
            )
            if columns != expected:
                raise UnsupportedStorageFormat("database table columns are unsupported")
        indexes = connection.execute("PRAGMA index_list(cancellations)").fetchmany(5)
        signatures: set[tuple[str, ...]] = set()
        for index in indexes:
            cols = tuple(
                row[2]
                for row in connection.execute(f"PRAGMA index_info('{index[1]}')").fetchmany(4)
            )
            if index[2] == 1:
                signatures.add(cols)
        if signatures != {("submission_id",), ("request_id",)}:
            raise UnsupportedStorageFormat("database uniqueness constraints are unsupported")

    def _validate_metadata(self, connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT typeof(key), length(CAST(key AS BLOB)), "
            "typeof(value), length(CAST(value AS BLOB)) "
            "FROM cancellation_metadata LIMIT 4"
        ).fetchmany(4)
        if len(rows) != 3:
            raise StorageCorruptionError("cancellation metadata is malformed")
        for key_type, key_len, value_type, value_len in rows:
            if (
                key_type != "text"
                or not 1 <= key_len <= 32
                or value_type != "text"
                or not 1 <= value_len <= 64
            ):
                raise StorageCorruptionError("cancellation metadata is malformed")
        metadata_rows = connection.execute(
            "SELECT CASE WHEN length(CAST(key AS BLOB)) <= 32 THEN key ELSE NULL END "
            "FROM cancellation_metadata LIMIT 4"
        ).fetchmany(4)
        keys = tuple(row[0] for row in metadata_rows)
        if len(keys) != 3 or set(keys) != {"format_id", "format_version", "runtime_id"}:
            raise StorageCorruptionError("cancellation metadata is malformed")
        metadata = {key: self._metadata(connection, key) for key in keys}
        if metadata["format_id"] != _FORMAT_ID or metadata["format_version"] != str(_VERSION):
            raise StorageCorruptionError("cancellation metadata does not match its format")
        try:
            _ID.validate_python(metadata["runtime_id"], strict=True)
        except ValidationError as error:
            raise StorageCorruptionError("cancellation Runtime metadata is malformed") from error

    def _metadata(self, connection: sqlite3.Connection, key: str) -> str:
        row = connection.execute(
            "SELECT CASE WHEN length(CAST(value AS BLOB)) <= 64 THEN value ELSE NULL END "
            "FROM cancellation_metadata WHERE key = ? LIMIT 1",
            (key,),
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            raise StorageCorruptionError("cancellation metadata is missing")
        return row[0]

    def _check_state(self, connection: sqlite3.Connection) -> tuple[int, tuple[int, ...]]:
        app, version = self._header(connection)
        if app != _APP_ID or version != _VERSION:
            raise UnsupportedStorageFormat("database format identity or version changed")
        self._validate_schema(connection)
        self._validate_metadata(connection)
        if self._metadata(connection, "runtime_id") != self._runtime_id:
            raise CancellationConflict("store belongs to another Runtime")
        head_rows = connection.execute(
            "SELECT typeof(singleton), "
            "CASE WHEN typeof(singleton)='integer' AND singleton=1 THEN singleton END, "
            "typeof(sequence), "
            "CASE WHEN typeof(sequence)='integer' AND sequence BETWEEN 0 AND 1024 "
            "THEN sequence END "
            "FROM cancellation_head LIMIT 2"
        ).fetchmany(2)
        if (
            len(head_rows) != 1
            or head_rows[0][0] != "integer"
            or head_rows[0][1] != 1
            or head_rows[0][2] != "integer"
        ):
            raise StorageCorruptionError("cancellation head is malformed")
        head = self._db_int(head_rows[0][3])
        rows = connection.execute(
            "SELECT typeof(sequence), "
            "CASE WHEN typeof(sequence)='integer' AND sequence BETWEEN 1 AND 1024 "
            "THEN sequence END, "
            "typeof(submission_id), length(CAST(submission_id AS BLOB)), "
            "typeof(request_id), length(CAST(request_id AS BLOB)), "
            "typeof(project_id), length(CAST(project_id AS BLOB)), "
            "typeof(task_id), length(CAST(task_id AS BLOB)), "
            "typeof(request_sha256), length(CAST(request_sha256 AS BLOB)), "
            "typeof(index_sha256), length(CAST(index_sha256 AS BLOB)), "
            "CASE WHEN typeof(submission_id)='text' "
            "AND length(CAST(submission_id AS BLOB)) BETWEEN 1 AND 64 THEN submission_id END, "
            "CASE WHEN typeof(request_id)='text' "
            "AND length(CAST(request_id AS BLOB)) BETWEEN 1 AND 64 THEN request_id END, "
            "CASE WHEN typeof(project_id)='text' "
            "AND length(CAST(project_id AS BLOB)) BETWEEN 1 AND 64 THEN project_id END, "
            "CASE WHEN typeof(task_id)='text' "
            "AND length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64 THEN task_id END, "
            "CASE WHEN typeof(request_sha256)='text' "
            "AND length(CAST(request_sha256 AS BLOB))=64 THEN request_sha256 END, "
            "CASE WHEN typeof(index_sha256)='text' "
            "AND length(CAST(index_sha256 AS BLOB))=64 THEN index_sha256 END "
            "FROM cancellations ORDER BY sequence LIMIT 1025"
        ).fetchmany(1025)
        if head < 0 or head > _MAX_SEQUENCE or len(rows) != head:
            raise StorageCorruptionError("cancellation head does not match retained sequence keys")
        sequences: list[int] = []
        for row in rows:
            if (
                row[0] != "integer"
                or row[2] != "text"
                or row[4] != "text"
                or row[6] != "text"
                or row[8] != "text"
                or row[10] != "text"
                or row[12] != "text"
            ):
                raise StorageCorruptionError("cancellation index has invalid storage types")
            if any(
                type(row[index]) is not int or not 1 <= row[index] <= 64
                for index in (3, 5, 7, 9, 11, 13)
            ):
                raise StorageCorruptionError("cancellation index has invalid byte lengths")
            sequence = self._db_int(row[1])
            submission_id, request_id, project_id, task_id, request_digest, index_digest = row[
                14:20
            ]
            try:
                self._validate_id(submission_id)
                self._validate_id(request_id)
                self._validate_id(project_id)
                self._validate_id(task_id)
                self._validate_digest(request_digest)
                self._validate_digest(index_digest)
                expected = self._index_digest(
                    sequence,
                    self._runtime_id,
                    submission_id,
                    request_id,
                    project_id,
                    task_id,
                    request_digest,
                )
            except CancellationInvalidInput as error:
                raise StorageCorruptionError("cancellation index identity is malformed") from error
            if expected != index_digest:
                raise StorageCorruptionError("cancellation index checksum does not match")
            sequences.append(sequence)
        if tuple(sequences) != tuple(range(1, head + 1)):
            raise StorageCorruptionError("cancellation sequence index is malformed")
        return head, tuple(sequences)

    def _load_row(self, connection: sqlite3.Connection, sequence: int) -> StoredFixtureCancellation:
        row = connection.execute(
            "SELECT typeof(submission_id), length(CAST(submission_id AS BLOB)), "
            "typeof(request_id), length(CAST(request_id AS BLOB)), "
            "typeof(project_id), length(CAST(project_id AS BLOB)), "
            "typeof(task_id), length(CAST(task_id AS BLOB)), "
            "typeof(request_sha256), length(CAST(request_sha256 AS BLOB)), "
            "typeof(request_json), length(CAST(request_json AS BLOB)), "
            "typeof(receipt_json), length(CAST(receipt_json AS BLOB)), "
            "typeof(index_sha256), length(CAST(index_sha256 AS BLOB)) "
            "FROM cancellations WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("cancellation sequence references a missing row")
        limits = (64, 64, 64, 64, 64, _MAX_REQUEST, _MAX_RECEIPT, 64)
        if any(
            row[i * 2] != "text" or row[i * 2 + 1] > limits[i] or row[i * 2 + 1] < 1
            for i in range(8)
        ):
            raise StorageCorruptionError("cancellation row has invalid storage types or sizes")
        values = connection.execute(
            "SELECT submission_id, request_id, project_id, task_id, request_sha256, "
            "request_json, receipt_json, index_sha256 "
            "FROM cancellations WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        try:
            (
                submission_id,
                request_id,
                project_id,
                task_id,
                digest,
                request_json,
                receipt_json,
                index_digest,
            ) = values
            request = FixtureCancellationRequest.model_validate_json(request_json)
            if _canonical(request) != request_json:
                raise ValueError("request JSON is not canonical")
            receipt = FixtureCancellationReceipt.model_validate_json(receipt_json)
            if _canonical(receipt) != receipt_json:
                raise ValueError("receipt JSON is not canonical")
            stored = StoredFixtureCancellation(request=request, receipt=receipt)
            if (
                hashlib.sha256(request_json.encode("ascii")).hexdigest() != digest
                or request.request_sha256 != digest
                or receipt.request_sha256 != digest
                or receipt.sequence != sequence
                or submission_id != request.submission_id
                or request_id != request.request_id
                or project_id != request.scope.project_id
                or task_id != request.scope.task_id
                or receipt.runtime_id != self._runtime_id
                or self._index_digest(
                    sequence,
                    self._runtime_id,
                    submission_id,
                    request_id,
                    project_id,
                    task_id,
                    digest,
                )
                != index_digest
            ):
                raise ValueError("stored cancellation index does not agree")
            return stored
        except (ValidationError, TypeError, ValueError, UnicodeError) as error:
            raise StorageCorruptionError(
                "stored cancellation is malformed or inconsistent"
            ) from error

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout = {int(self._timeout * 1000)}")
            if validate:
                app, version = self._header(connection)
                if app != _APP_ID or version != _VERSION:
                    raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
            raise StorageCorruptionError("cancellation database operation failed") from error
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @staticmethod
    def _header(connection: sqlite3.Connection) -> tuple[int, int]:
        return connection.execute("PRAGMA application_id").fetchone()[0], connection.execute(
            "PRAGMA user_version"
        ).fetchone()[0]

    @staticmethod
    def _objects(connection: sqlite3.Connection) -> set[tuple[str, str]]:
        rows = connection.execute(
            "SELECT CASE WHEN length(CAST(type AS BLOB)) <= 16 THEN type END, "
            "CASE WHEN length(CAST(name AS BLOB)) <= 64 THEN name END "
            "FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 6"
        ).fetchmany(6)
        if any(row[0] is None or row[1] is None for row in rows):
            raise UnsupportedStorageFormat("database has an oversized schema object")
        return {(row[0], row[1]) for row in rows}

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int:
            raise StorageCorruptionError("cancellation index contains a non-integer")
        return value

    @staticmethod
    def _validate_id(value: str) -> str:
        try:
            return _ID.validate_python(value, strict=True)
        except (ValidationError, TypeError) as error:
            raise CancellationInvalidInput("identifier is invalid") from error

    @staticmethod
    def _validate_digest(value: object) -> str:
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        ):
            raise CancellationInvalidInput("digest is invalid")
        return value

    @staticmethod
    def _index_digest(
        sequence: int,
        runtime_id: str,
        submission_id: str,
        request_id: str,
        project_id: str,
        task_id: str,
        request_sha256: str,
    ) -> str:
        payload = json.dumps(
            {
                "sequence": sequence,
                "runtime_id": runtime_id,
                "submission_id": submission_id,
                "request_id": request_id,
                "project_id": project_id,
                "task_id": task_id,
                "request_sha256": request_sha256,
            },
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _validate_request(value: FixtureCancellationRequest) -> FixtureCancellationRequest:
        try:
            if not isinstance(value, FixtureCancellationRequest):
                raise TypeError("request must be a FixtureCancellationRequest")
            return FixtureCancellationRequest.model_validate_json(_canonical(value))
        except (ValidationError, TypeError, ValueError) as error:
            raise CancellationInvalidInput("cancellation request is invalid") from error

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        code = getattr(error, "sqlite_errorcode", None)
        if "not a database" in message:
            raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
        if (code is not None and code & 0xFF == sqlite3.SQLITE_FULL) or any(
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
                "disk is full",
            )
        ):
            raise StorageUnavailable("cancellation database is busy or unavailable") from error
        raise StorageCorruptionError("cancellation database operation failed") from error


__all__ = ["SQLiteFixtureCancellationStore"]
