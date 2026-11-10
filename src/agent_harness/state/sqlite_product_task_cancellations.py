"""Existing-only SQLite persistence for Product Task cancellation intents."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import ProductTaskCancellationRequest
from agent_harness.contracts.common import OpaqueId
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_task_cancellations import (
    ProductTaskCancellationConflict,
    ProductTaskCancellationInvalidInput,
    ProductTaskCancellationPage,
    ProductTaskCancellationPageCursor,
    ProductTaskCancellationProjectPage,
    ProductTaskCancellationProjectPageCursor,
    ProductTaskCancellationReceipt,
    ProductTaskCancellationStoreFull,
    StoredProductTaskCancellation,
)

_FORMAT_ID = "agent-harness-product-task-cancellations"
_APPLICATION_ID = 1_096_111_187
_FORMAT_VERSION = 1
_MAX_PAGE_SIZE = 64
_MAX_PROJECT_SCAN_ROWS = 256
_MAX_SIGNED_64 = 2**63 - 1
_MAX_ID_BYTES = 64
_MAX_TIMESTAMP_BYTES = 64
_MAX_SHA256_BYTES = 64
_MAX_REQUEST_BYTES = 512
_OPAQUE_ID = TypeAdapter(OpaqueId)
_SCHEMA = {
    "metadata": (
        "CREATE TABLE metadata (key TEXT PRIMARY KEY CHECK(length(CAST(key AS BLOB)) <= 64), "
        "value TEXT NOT NULL CHECK(length(CAST(value AS BLOB)) <= 128))"
    ),
    "head": (
        "CREATE TABLE head (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
        "sequence INTEGER NOT NULL CHECK(sequence >= 0), record_sha256 TEXT NOT NULL "
        "CHECK((sequence=0 AND record_sha256='') OR "
        "(sequence>0 AND length(CAST(record_sha256 AS BLOB))=64)))"
    ),
    "requests": (
        "CREATE TABLE requests (sequence INTEGER PRIMARY KEY CHECK(sequence > 0), "
        "project_id TEXT NOT NULL CHECK(length(CAST(project_id AS BLOB)) BETWEEN 1 AND 64), "
        "task_id TEXT NOT NULL CHECK(length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64), "
        "client_request_id TEXT NOT NULL "
        "CHECK(length(CAST(client_request_id AS BLOB)) BETWEEN 1 AND 64), "
        "request_json TEXT NOT NULL "
        "CHECK(length(CAST(request_json AS BLOB)) BETWEEN 1 AND 512), "
        "request_sha256 TEXT NOT NULL CHECK(length(CAST(request_sha256 AS BLOB))=64), "
        "recorded_at TEXT NOT NULL "
        "CHECK(length(CAST(recorded_at AS BLOB)) BETWEEN 1 AND 64), "
        "previous_record_sha256 TEXT NOT NULL "
        "CHECK(previous_record_sha256='' OR length(CAST(previous_record_sha256 AS BLOB))=64), "
        "record_sha256 TEXT NOT NULL CHECK(length(CAST(record_sha256 AS BLOB))=64), "
        "UNIQUE(project_id, task_id, client_request_id))"
    ),
}
_INDEXES = {
    "requests_task_sequence": (
        "CREATE INDEX requests_task_sequence ON requests(project_id, task_id, sequence)"
    )
}
_TRIGGERS = {
    "requests_no_update": (
        "CREATE TRIGGER requests_no_update BEFORE UPDATE ON requests "
        "BEGIN SELECT RAISE(ABORT, 'Product Task cancellation intent is immutable'); END"
    ),
    "requests_no_delete": (
        "CREATE TRIGGER requests_no_delete BEFORE DELETE ON requests "
        "BEGIN SELECT RAISE(ABORT, 'Product Task cancellation intent is retained'); END"
    ),
}
_OBJECTS = {
    **{("table", name): ddl for name, ddl in _SCHEMA.items()},
    **{("index", name): ddl for name, ddl in _INDEXES.items()},
    **{("trigger", name): ddl for name, ddl in _TRIGGERS.items()},
}


def _canonical(value: Any) -> str:
    return json.dumps(
        value.model_dump(mode="json", warnings=False) if hasattr(value, "model_dump") else value,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _normalize_sql(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").lower()


def _timestamp_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _record_digest(
    *,
    sequence: int,
    project_id: str,
    task_id: str,
    client_request_id: str,
    request_json: str,
    request_sha256: str,
    recorded_at: str,
    previous_record_sha256: str,
) -> str:
    payload = {
        "sequence": sequence,
        "project_id": project_id,
        "task_id": task_id,
        "client_request_id": client_request_id,
        "request_json": request_json,
        "request_sha256": request_sha256,
        "recorded_at": recorded_at,
        "previous_record_sha256": previous_record_sha256,
    }
    canonical = json.dumps(
        payload, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    )
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


class SQLiteProductTaskCancellationStore:
    """Existing-file-only Product cancellation intent store with explicit provisioning."""

    def __init__(self, path: Path, *, timeout: float = 0.05) -> None:
        self._set_options(path, timeout)
        if not self._path.is_file():
            raise StorageUnavailable("Product Task cancellation database does not exist")
        with self._transaction():
            pass

    @classmethod
    def initialize(cls, path: Path, *, timeout: float = 0.05) -> SQLiteProductTaskCancellationStore:
        """Explicitly create an empty store or validate an existing supported store."""
        store = cls.__new__(cls)
        store._set_options(path, timeout)
        try:
            with store._connection(create=True) as connection:
                connection.execute("BEGIN IMMEDIATE")
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                objects = store._objects(connection)
                if app_id == _APPLICATION_ID and version == _FORMAT_VERSION:
                    store._validate_schema(connection, objects)
                    store._validate_metadata(connection)
                    connection.rollback()
                    return cls(path, timeout=timeout)
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "Product Task cancellation database format is unsupported"
                    )
                for ddl in _SCHEMA.values():
                    connection.execute(ddl)
                for ddl in _INDEXES.values():
                    connection.execute(ddl)
                for ddl in _TRIGGERS.values():
                    connection.execute(ddl)
                connection.executemany(
                    "INSERT INTO metadata(key, value) VALUES (?, ?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                connection.execute(
                    "INSERT INTO head(singleton, sequence, record_sha256) VALUES (1, 0, '')"
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")
                connection.commit()
        except sqlite3.OperationalError as error:
            store._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat(
                    "file is not a Product Task cancellation SQLite database"
                ) from error
            raise StorageCorruptionError(
                "could not initialize Product Task cancellation database"
            ) from error
        return cls(path, timeout=timeout)

    def register(self, request_json: bytes) -> StoredProductTaskCancellation:
        request, canonical_request, request_sha256 = self._validate_request_json(request_json)
        with self._transaction(write=True) as connection:
            head, previous_record_sha256 = self._head(connection)
            existing = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
                "AND client_request_id=?",
                (request.project_id, request.task_id, request.client_request_id),
            ).fetchone()
            if existing is not None:
                stored = self._load_row(connection, self._db_int(existing[0]))
                if stored.request.canonical_request_json == canonical_request:
                    return stored
                raise ProductTaskCancellationConflict(
                    "cancellation request identity was reused with different content"
                )
            if head >= _MAX_SIGNED_64:
                raise ProductTaskCancellationStoreFull(
                    "Product Task cancellation sequence is exhausted"
                )
            sequence = head + 1
            recorded_at = datetime.now(UTC)
            recorded_at_text = _timestamp_text(recorded_at)
            record_sha256 = _record_digest(
                sequence=sequence,
                project_id=request.project_id,
                task_id=request.task_id,
                client_request_id=request.client_request_id,
                request_json=canonical_request,
                request_sha256=request_sha256,
                recorded_at=recorded_at_text,
                previous_record_sha256=previous_record_sha256,
            )
            connection.execute(
                "INSERT INTO requests(sequence, project_id, task_id, client_request_id, "
                "request_json, request_sha256, recorded_at, previous_record_sha256, "
                "record_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sequence,
                    request.project_id,
                    request.task_id,
                    request.client_request_id,
                    canonical_request,
                    request_sha256,
                    recorded_at_text,
                    previous_record_sha256,
                    record_sha256,
                ),
            )
            connection.execute(
                "UPDATE head SET sequence=?, record_sha256=? "
                "WHERE singleton=1 AND sequence=? AND record_sha256=?",
                (sequence, record_sha256, head, previous_record_sha256),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("Product Task cancellation head could not be advanced")
            return StoredProductTaskCancellation(
                request=request,
                receipt=ProductTaskCancellationReceipt(
                    project_id=request.project_id,
                    task_id=request.task_id,
                    client_request_id=request.client_request_id,
                    sequence=sequence,
                    request_sha256=request_sha256,
                    recorded_at=recorded_at,
                ),
            )

    def get_by_identity(
        self, project_id: str, task_id: str, client_request_id: str
    ) -> StoredProductTaskCancellation | None:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        with self._transaction() as connection:
            self._head(connection)
            row = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
                "AND client_request_id=? LIMIT 1",
                (project, task, request_id),
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def list_for_task(
        self,
        project_id: str,
        task_id: str,
        *,
        limit: int = 64,
        cursor: ProductTaskCancellationPageCursor | None = None,
    ) -> ProductTaskCancellationPage:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        if type(limit) is not int or not 1 <= limit <= _MAX_PAGE_SIZE:
            raise ProductTaskCancellationInvalidInput("limit must be an integer from 1 through 64")
        normalized_cursor: ProductTaskCancellationPageCursor | None = None
        if cursor is not None:
            if not isinstance(cursor, ProductTaskCancellationPageCursor):
                raise ProductTaskCancellationInvalidInput("cursor is invalid")
            try:
                normalized_cursor = ProductTaskCancellationPageCursor.model_validate_json(
                    _canonical(cursor)
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise ProductTaskCancellationInvalidInput("cursor is invalid") from error
            if normalized_cursor.project_id != project or normalized_cursor.task_id != task:
                raise ProductTaskCancellationInvalidInput(
                    "cursor Project or Task does not match the request"
                )
        with self._transaction() as connection:
            head, _ = self._head(connection)
            through = head if normalized_cursor is None else normalized_cursor.through_sequence
            after = 0 if normalized_cursor is None else normalized_cursor.after_sequence
            if through > head:
                raise ProductTaskCancellationInvalidInput("cursor watermark is ahead of the store")
            rows = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
                "AND sequence>? AND sequence<=? ORDER BY sequence LIMIT ?",
                (project, task, after, through, limit + 1),
            ).fetchall()
            has_more = len(rows) > limit
            chosen = rows[:limit]
            records = tuple(self._load_row(connection, self._db_int(row[0])) for row in chosen)
            next_cursor = (
                ProductTaskCancellationPageCursor(
                    project_id=project,
                    task_id=task,
                    after_sequence=records[-1].receipt.sequence,
                    through_sequence=through,
                )
                if has_more and records
                else None
            )
            return ProductTaskCancellationPage(
                project_id=project,
                task_id=task,
                requests=records,
                through_sequence=through,
                next_cursor=next_cursor,
            )

    def list_for_project(
        self,
        project_id: str,
        *,
        limit: int = 64,
        cursor: ProductTaskCancellationProjectPageCursor | None = None,
    ) -> ProductTaskCancellationProjectPage:
        project = self._validate_id(project_id, "project_id")
        if type(limit) is not int or not 1 <= limit <= _MAX_PAGE_SIZE:
            raise ProductTaskCancellationInvalidInput("limit must be an integer from 1 through 64")
        normalized_cursor: ProductTaskCancellationProjectPageCursor | None = None
        if cursor is not None:
            if not isinstance(cursor, ProductTaskCancellationProjectPageCursor):
                raise ProductTaskCancellationInvalidInput("cursor is invalid")
            try:
                normalized_cursor = ProductTaskCancellationProjectPageCursor.model_validate_json(
                    _canonical(cursor)
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise ProductTaskCancellationInvalidInput("cursor is invalid") from error
            if normalized_cursor.project_id != project:
                raise ProductTaskCancellationInvalidInput(
                    "cursor Project does not match the request"
                )
        with self._transaction() as connection:
            head, _ = self._head(connection)
            through = head if normalized_cursor is None else normalized_cursor.through_sequence
            after = 0 if normalized_cursor is None else normalized_cursor.after_sequence
            if through > head:
                raise ProductTaskCancellationInvalidInput("cursor watermark is ahead of the store")
            rows = connection.execute(
                "SELECT sequence FROM requests WHERE sequence>? AND sequence<=? "
                "ORDER BY sequence LIMIT ?",
                (after, through, _MAX_PROJECT_SCAN_ROWS),
            ).fetchall()
            records: list[StoredProductTaskCancellation] = []
            scanned = after
            for row in rows:
                sequence = self._db_int(row[0])
                record = self._load_row(connection, sequence)
                scanned = sequence
                if record.request.project_id == project:
                    records.append(record)
                    if len(records) == limit:
                        break
            has_more = (
                connection.execute(
                    "SELECT 1 FROM requests WHERE sequence>? AND sequence<=? LIMIT 1",
                    (scanned, through),
                ).fetchone()
                is not None
            )
            if not has_more:
                scanned = through
            next_cursor = (
                ProductTaskCancellationProjectPageCursor(
                    project_id=project,
                    after_sequence=scanned,
                    through_sequence=through,
                )
                if has_more
                else None
            )
            return ProductTaskCancellationProjectPage(
                project_id=project,
                requests=tuple(records),
                after_sequence=after,
                scanned_through_sequence=scanned,
                through_sequence=through,
                next_cursor=next_cursor,
            )

    def _set_options(self, path: Path, timeout: float) -> None:
        if not isinstance(path, Path) or not path.is_absolute():
            raise ProductTaskCancellationInvalidInput("path must be an absolute Path")
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise ProductTaskCancellationInvalidInput("timeout is outside the supported range")
        try:
            parent_exists = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable(
                "Product Task cancellation database parent is unavailable"
            ) from error
        if not parent_exists:
            raise ProductTaskCancellationInvalidInput(
                "database parent directory must already exist"
            )
        self._path = path
        self._timeout = float(timeout)

    @contextmanager
    def _connection(self, *, create: bool = False) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        mode = "rwc" if create else "rw"
        try:
            connection = sqlite3.connect(
                f"{self._path.as_uri()}?mode={mode}",
                uri=True,
                timeout=self._timeout,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat(
                    "file is not a Product Task cancellation SQLite database"
                ) from error
            raise StorageCorruptionError(
                "Product Task cancellation database operation failed"
            ) from error
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                self._check_state(connection)
                yield connection
                connection.commit()
            except sqlite3.OperationalError as error:
                if connection.in_transaction:
                    connection.rollback()
                self._raise_database_error(error)
            except sqlite3.DatabaseError as error:
                if connection.in_transaction:
                    connection.rollback()
                raise StorageCorruptionError(
                    "Product Task cancellation transaction failed"
                ) from error
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _check_state(self, connection: sqlite3.Connection) -> None:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != _APPLICATION_ID or version != _FORMAT_VERSION:
            raise UnsupportedStorageFormat(
                "Product Task cancellation database identity or version changed"
            )
        objects = self._objects(connection)
        self._validate_schema(connection, objects)
        self._validate_metadata(connection)
        self._head(connection)

    @staticmethod
    def _objects(connection: sqlite3.Connection) -> set[tuple[str, str]]:
        return {
            (row[0], row[1])
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
        }

    @staticmethod
    def _validate_schema(connection: sqlite3.Connection, objects: set[tuple[str, str]]) -> None:
        if objects != set(_OBJECTS):
            raise UnsupportedStorageFormat(
                "Product Task cancellation database schema has unexpected objects"
            )
        for (kind, name), ddl in _OBJECTS.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type=? AND name=?", (kind, name)
            ).fetchone()
            if (
                row is None
                or not isinstance(row[0], str)
                or _normalize_sql(row[0]) != _normalize_sql(ddl)
            ):
                raise UnsupportedStorageFormat(
                    "Product Task cancellation database schema is unsupported"
                )

    @staticmethod
    def _validate_metadata(connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute("SELECT key, value FROM metadata").fetchall()
            metadata = {row[0]: row[1] for row in rows}
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError(
                "Product Task cancellation metadata cannot be read"
            ) from error
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat(
                "Product Task cancellation database metadata is unsupported"
            )

    def _head(self, connection: sqlite3.Connection) -> tuple[int, str]:
        rows = connection.execute(
            "SELECT typeof(singleton), singleton, typeof(sequence), sequence, "
            "typeof(record_sha256), record_sha256 FROM head LIMIT 2"
        ).fetchall()
        if (
            len(rows) != 1
            or rows[0][0] != "integer"
            or type(rows[0][1]) is not int
            or rows[0][1] != 1
            or rows[0][2] != "integer"
            or type(rows[0][3]) is not int
            or not 0 <= rows[0][3] <= _MAX_SIGNED_64
            or rows[0][4] != "text"
            or type(rows[0][5]) is not str
        ):
            raise StorageCorruptionError("Product Task cancellation head is malformed")
        sequence, record_sha256 = rows[0][3], rows[0][5]
        latest = connection.execute(
            "SELECT sequence FROM requests ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if sequence == 0:
            if record_sha256 or latest is not None:
                raise StorageCorruptionError("empty Product Task cancellation head is inconsistent")
            return 0, ""
        if latest is None or type(latest[0]) is not int or latest[0] != sequence:
            raise StorageCorruptionError(
                "Product Task cancellation head does not match its latest request"
            )
        stored = self._load_row(connection, sequence)
        if stored.receipt.sequence != sequence:
            raise StorageCorruptionError(
                "Product Task cancellation head points to a different request"
            )
        row = connection.execute(
            "SELECT record_sha256 FROM requests WHERE sequence=?", (sequence,)
        ).fetchone()
        if row is None or row[0] != record_sha256:
            raise StorageCorruptionError(
                "Product Task cancellation head digest does not match its request"
            )
        return sequence, record_sha256

    def _load_row(
        self, connection: sqlite3.Connection, sequence: int
    ) -> StoredProductTaskCancellation:
        row = connection.execute(
            "SELECT typeof(sequence), sequence, typeof(project_id), project_id, "
            "typeof(task_id), task_id, typeof(client_request_id), client_request_id, "
            "typeof(request_json), request_json, typeof(request_sha256), request_sha256, "
            "typeof(recorded_at), recorded_at, typeof(previous_record_sha256), "
            "previous_record_sha256, typeof(record_sha256), record_sha256 "
            "FROM requests WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError(
                "Product Task cancellation sequence references a missing row"
            )
        if (
            row[0] != "integer"
            or type(row[1]) is not int
            or row[1] != sequence
            or row[2] != "text"
            or row[4] != "text"
            or row[6] != "text"
            or row[8] != "text"
            or row[10] != "text"
            or row[12] != "text"
            or row[14] != "text"
            or row[16] != "text"
        ):
            raise StorageCorruptionError("Product Task cancellation row has invalid storage types")
        (
            _,
            _,
            _,
            project_id,
            _,
            task_id,
            _,
            client_request_id,
            _,
            request_json,
            _,
            request_sha256,
            _,
            recorded_at,
            _,
            previous_record_sha256,
            _,
            record_sha256,
        ) = row
        try:
            sizes = (
                (project_id, _MAX_ID_BYTES),
                (task_id, _MAX_ID_BYTES),
                (client_request_id, _MAX_ID_BYTES),
                (request_sha256, _MAX_SHA256_BYTES),
                (recorded_at, _MAX_TIMESTAMP_BYTES),
                (record_sha256, _MAX_SHA256_BYTES),
            )
            if any(
                not isinstance(value, str) or not 1 <= len(value.encode("ascii")) <= limit
                for value, limit in sizes
            ):
                raise ValueError("Product Task cancellation row has invalid byte sizes")
            if (
                not isinstance(previous_record_sha256, str)
                or (sequence == 1 and previous_record_sha256 != "")
                or (sequence > 1 and not self._is_digest(previous_record_sha256))
            ):
                raise ValueError("Product Task cancellation predecessor digest is malformed")
            if not isinstance(request_json, str) or not (
                1 <= len(request_json.encode("ascii")) <= _MAX_REQUEST_BYTES
            ):
                raise ValueError("Product Task cancellation JSON has invalid size or encoding")
            project_id = self._validate_id(project_id, "project_id")
            task_id = self._validate_id(task_id, "task_id")
            client_request_id = self._validate_id(client_request_id, "client_request_id")
            request = ProductTaskCancellationRequest.model_validate_json(request_json)
            if (
                request.canonical_request_json != request_json
                or request.project_id != project_id
                or request.task_id != task_id
                or request.client_request_id != client_request_id
                or request.request_sha256 != request_sha256
            ):
                raise ValueError("Product Task cancellation request index does not agree")
            expected_record_sha256 = _record_digest(
                sequence=sequence,
                project_id=project_id,
                task_id=task_id,
                client_request_id=client_request_id,
                request_json=request_json,
                request_sha256=request_sha256,
                recorded_at=recorded_at,
                previous_record_sha256=previous_record_sha256,
            )
            if record_sha256 != expected_record_sha256:
                raise ValueError("Product Task cancellation row digest does not match")
            parsed_at = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
            receipt = ProductTaskCancellationReceipt(
                project_id=project_id,
                task_id=task_id,
                client_request_id=client_request_id,
                sequence=sequence,
                request_sha256=request_sha256,
                recorded_at=parsed_at,
            )
            if _timestamp_text(receipt.recorded_at) != recorded_at:
                raise ValueError("Product Task cancellation timestamp is not canonical")
            return StoredProductTaskCancellation(request=request, receipt=receipt)
        except (
            ProductTaskCancellationInvalidInput,
            ValidationError,
            TypeError,
            ValueError,
            UnicodeError,
        ) as error:
            raise StorageCorruptionError(
                "Product Task cancellation row is malformed or inconsistent"
            ) from error

    @classmethod
    def _validate_request_json(
        cls, request_json: bytes
    ) -> tuple[ProductTaskCancellationRequest, str, str]:
        if not isinstance(request_json, bytes) or not (
            1 <= len(request_json) <= _MAX_REQUEST_BYTES
        ):
            raise ProductTaskCancellationInvalidInput("request JSON must be bounded bytes")
        try:
            request = ProductTaskCancellationRequest.model_validate_json(request_json)
            canonical = request.canonical_request_json
            if canonical != request_json.decode("ascii"):
                raise ValueError("request JSON is not canonical")
            return request, canonical, request.request_sha256
        except (ValidationError, TypeError, ValueError, UnicodeError) as error:
            raise ProductTaskCancellationInvalidInput(
                "request JSON is not a canonical Product Task cancellation request"
            ) from error

    @staticmethod
    def _validate_id(value: str, field: str) -> str:
        try:
            return _OPAQUE_ID.validate_python(value)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskCancellationInvalidInput(f"{field} is invalid") from error

    @staticmethod
    def _is_digest(value: object) -> bool:
        return (
            isinstance(value, str)
            and len(value) == 64
            and all(character in "0123456789abcdef" for character in value)
        )

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int:
            raise StorageCorruptionError("Product Task cancellation index is malformed")
        return value

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        detail = str(error).lower()
        if "locked" in detail or "busy" in detail:
            raise StorageUnavailable("Product Task cancellation database is busy") from error
        raise StorageCorruptionError(
            "Product Task cancellation database operation failed"
        ) from error


__all__ = ["SQLiteProductTaskCancellationStore"]
