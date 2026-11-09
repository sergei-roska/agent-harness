"""SQLite persistence for the Product-only submission queue."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.product_submission import (
    MAX_PRODUCT_SUBMISSION_BYTES,
    ProductTaskSubmissionRequest,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_submissions import (
    ProductSubmissionConflict,
    ProductSubmissionInvalidInput,
    ProductSubmissionPage,
    ProductSubmissionPageCursor,
    ProductSubmissionReceipt,
    ProductSubmissionStoreFull,
    StoredProductSubmission,
)

_FORMAT_ID = "agent-harness-product-submissions"
_APPLICATION_ID = 1_096_111_185
_FORMAT_VERSION = 1
_MAX_PAGE_SIZE = 64
_MAX_SIGNED_64 = 2**63 - 1
_MAX_ID_BYTES = 64
_MAX_TIMESTAMP_BYTES = 64
_MAX_SHA256_BYTES = 64
_MAX_REQUEST_BYTES = MAX_PRODUCT_SUBMISSION_BYTES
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
    "submissions": (
        "CREATE TABLE submissions (sequence INTEGER PRIMARY KEY CHECK(sequence > 0), "
        "project_id TEXT NOT NULL CHECK(length(CAST(project_id AS BLOB)) BETWEEN 1 AND 64), "
        "client_request_id TEXT NOT NULL "
        "CHECK(length(CAST(client_request_id AS BLOB)) BETWEEN 1 AND 64), "
        "task_id TEXT NOT NULL CHECK(length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64), "
        "snapshot_id TEXT NOT NULL CHECK(length(CAST(snapshot_id AS BLOB)) BETWEEN 1 AND 64), "
        "request_json TEXT NOT NULL "
        "CHECK(length(CAST(request_json AS BLOB)) BETWEEN 1 AND "
        f"{_MAX_REQUEST_BYTES}), "
        "request_sha256 TEXT NOT NULL CHECK(length(CAST(request_sha256 AS BLOB))=64), "
        "recorded_at TEXT NOT NULL CHECK(length(CAST(recorded_at AS BLOB)) BETWEEN 1 AND 64), "
        "previous_record_sha256 TEXT NOT NULL "
        "CHECK(previous_record_sha256='' OR length(CAST(previous_record_sha256 AS BLOB))=64), "
        "record_sha256 TEXT NOT NULL CHECK(length(CAST(record_sha256 AS BLOB))=64), "
        "UNIQUE(project_id, client_request_id), UNIQUE(project_id, task_id))"
    ),
    "deliveries": (
        "CREATE TABLE deliveries (sequence INTEGER NOT NULL UNIQUE "
        "REFERENCES submissions(sequence) ON DELETE RESTRICT, "
        "project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "delivery_state TEXT NOT NULL CHECK(delivery_state IN ('QUEUED','RECONCILED')), "
        "task_revision INTEGER, initial_run_id TEXT, reconciled_at TEXT, "
        "state_sha256 TEXT NOT NULL CHECK(length(CAST(state_sha256 AS BLOB))=64), "
        "PRIMARY KEY(project_id, task_id), "
        "FOREIGN KEY(project_id, task_id) REFERENCES submissions(project_id, task_id) "
        "ON DELETE RESTRICT, "
        "CHECK((delivery_state='QUEUED' AND task_revision IS NULL AND initial_run_id IS NULL "
        "AND reconciled_at IS NULL) OR (delivery_state='RECONCILED' "
        "AND typeof(task_revision)='integer' AND task_revision > 0 "
        "AND typeof(initial_run_id)='text' "
        "AND length(CAST(initial_run_id AS BLOB)) BETWEEN 1 AND 64 "
        "AND typeof(reconciled_at)='text' "
        "AND length(CAST(reconciled_at AS BLOB)) BETWEEN 1 AND 64)))"
    ),
}
_INDEXES = {
    "queued_project_sequence": (
        "CREATE INDEX queued_project_sequence ON deliveries(project_id, delivery_state, sequence)"
    )
}
_TRIGGERS = {
    "submissions_no_update": (
        "CREATE TRIGGER submissions_no_update BEFORE UPDATE ON submissions "
        "BEGIN SELECT RAISE(ABORT, 'Product submission request is immutable'); END"
    ),
    "submissions_no_delete": (
        "CREATE TRIGGER submissions_no_delete BEFORE DELETE ON submissions "
        "BEGIN SELECT RAISE(ABORT, 'Product submission request is retained'); END"
    ),
    "deliveries_no_delete": (
        "CREATE TRIGGER deliveries_no_delete BEFORE DELETE ON deliveries "
        "BEGIN SELECT RAISE(ABORT, 'Product submission delivery is retained'); END"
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


def _canonical_digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _normalize_sql(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").lower()


def _timestamp_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _record_digest(
    *,
    sequence: int,
    project_id: str,
    client_request_id: str,
    task_id: str,
    snapshot_id: str,
    request_json: str,
    request_sha256: str,
    recorded_at: str,
    previous_record_sha256: str,
) -> str:
    return _canonical_digest(
        {
            "sequence": sequence,
            "project_id": project_id,
            "client_request_id": client_request_id,
            "task_id": task_id,
            "snapshot_id": snapshot_id,
            "request_json": request_json,
            "request_sha256": request_sha256,
            "recorded_at": recorded_at,
            "previous_record_sha256": previous_record_sha256,
        }
    )


def _delivery_digest(
    *,
    project_id: str,
    task_id: str,
    delivery_state: str,
    task_revision: int | None,
    initial_run_id: str | None,
    reconciled_at: str | None,
) -> str:
    return _canonical_digest(
        {
            "project_id": project_id,
            "task_id": task_id,
            "delivery_state": delivery_state,
            "task_revision": task_revision,
            "initial_run_id": initial_run_id,
            "reconciled_at": reconciled_at,
        }
    )


class SQLiteProductSubmissionStore:
    """Existing-file-only Product submission store with explicit provisioning."""

    def __init__(self, path: Path, *, timeout: float = 0.05) -> None:
        self._set_options(path, timeout)
        if not self._path.is_file():
            raise StorageUnavailable("Product submission database does not exist")
        with self._transaction():
            pass

    @classmethod
    def initialize(cls, path: Path, *, timeout: float = 0.05) -> SQLiteProductSubmissionStore:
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
                        "Product submission database format is unsupported"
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
                    "file is not a Product submission SQLite database"
                ) from error
            raise StorageCorruptionError(
                "could not initialize Product submission database"
            ) from error
        return cls(path, timeout=timeout)

    def register(self, request_json: bytes, snapshot_id: str) -> StoredProductSubmission:
        request, canonical_request, request_sha256 = self._validate_request_json(request_json)
        normalized_snapshot_id = self._validate_id(snapshot_id, "snapshot_id")
        with self._transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT sequence FROM submissions WHERE project_id=? AND client_request_id=?",
                (request.project_id, request.client_request_id),
            ).fetchone()
            if existing is not None:
                stored = self._load_row(connection, self._db_int(existing[0]))
                if stored.request.canonical_request_json == canonical_request:
                    return stored
                raise ProductSubmissionConflict(
                    "Project request identity already contains different request data"
                )

            head, previous_digest = self._head(connection)
            if head >= _MAX_SIGNED_64:
                raise ProductSubmissionStoreFull("Product submission sequence is exhausted")
            sequence = head + 1
            task_id = self._new_task_id(connection, request.project_id)
            recorded_at = _timestamp_text(datetime.now(UTC))
            record_sha256 = _record_digest(
                sequence=sequence,
                project_id=request.project_id,
                client_request_id=request.client_request_id,
                task_id=task_id,
                snapshot_id=normalized_snapshot_id,
                request_json=canonical_request,
                request_sha256=request_sha256,
                recorded_at=recorded_at,
                previous_record_sha256=previous_digest,
            )
            state_sha256 = _delivery_digest(
                project_id=request.project_id,
                task_id=task_id,
                delivery_state="QUEUED",
                task_revision=None,
                initial_run_id=None,
                reconciled_at=None,
            )
            connection.execute(
                "INSERT INTO submissions(sequence, project_id, client_request_id, task_id, "
                "snapshot_id, request_json, request_sha256, recorded_at, "
                "previous_record_sha256, record_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sequence,
                    request.project_id,
                    request.client_request_id,
                    task_id,
                    normalized_snapshot_id,
                    canonical_request,
                    request_sha256,
                    recorded_at,
                    previous_digest,
                    record_sha256,
                ),
            )
            connection.execute(
                "INSERT INTO deliveries(sequence, project_id, task_id, delivery_state, "
                "task_revision, initial_run_id, reconciled_at, state_sha256) "
                "VALUES (?, ?, ?, 'QUEUED', NULL, NULL, NULL, ?)",
                (sequence, request.project_id, task_id, state_sha256),
            )
            connection.execute(
                "UPDATE head SET sequence=?, record_sha256=? WHERE singleton=1 AND sequence=?",
                (sequence, record_sha256, head),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("Product submission head could not be advanced")
            return self._load_row(connection, sequence)

    def get_by_request(
        self, project_id: str, client_request_id: str
    ) -> StoredProductSubmission | None:
        project = self._validate_id(project_id, "project_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT sequence FROM submissions WHERE project_id=? AND client_request_id=?",
                (project, request_id),
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def get_by_task(self, project_id: str, task_id: str) -> StoredProductSubmission | None:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT sequence FROM submissions WHERE project_id=? AND task_id=?",
                (project, task),
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def list_queued(
        self,
        project_id: str,
        *,
        page_size: int = _MAX_PAGE_SIZE,
        after: ProductSubmissionPageCursor | None = None,
    ) -> ProductSubmissionPage:
        project = self._validate_id(project_id, "project_id")
        if type(page_size) is not int or not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise ProductSubmissionInvalidInput("page_size must be an integer from 1 through 64")
        cursor: ProductSubmissionPageCursor | None = None
        if after is not None:
            if not isinstance(after, ProductSubmissionPageCursor):
                raise ProductSubmissionInvalidInput("after must be a ProductSubmissionPageCursor")
            try:
                cursor = ProductSubmissionPageCursor.model_validate_json(after.model_dump_json())
            except (ValidationError, TypeError, ValueError) as error:
                raise ProductSubmissionInvalidInput("submission cursor is invalid") from error
            if cursor.project_id != project:
                raise ProductSubmissionInvalidInput("submission cursor belongs to another Project")

        with self._transaction() as connection:
            head, _ = self._head(connection)
            if cursor is None:
                after_sequence = 0
                through_sequence = head
            else:
                after_sequence = cursor.after_sequence
                through_sequence = cursor.through_sequence
                if through_sequence > head:
                    raise ProductSubmissionInvalidInput("submission cursor is ahead of the store")
            rows = connection.execute(
                "SELECT s.sequence FROM submissions AS s JOIN deliveries AS d "
                "ON d.project_id=s.project_id AND d.task_id=s.task_id "
                "WHERE s.project_id=? AND d.delivery_state='QUEUED' "
                "AND s.sequence>? AND s.sequence<=? ORDER BY s.sequence LIMIT ?",
                (project, after_sequence, through_sequence, page_size + 1),
            ).fetchall()
            selected = rows[:page_size]
            items = tuple(self._load_row(connection, self._db_int(row[0])) for row in selected)
            next_cursor = None
            if len(rows) > page_size and selected:
                next_cursor = ProductSubmissionPageCursor(
                    project_id=project,
                    after_sequence=items[-1].receipt.sequence,
                    through_sequence=through_sequence,
                )
            return ProductSubmissionPage(
                project_id=project,
                items=items,
                through_sequence=through_sequence,
                next_cursor=next_cursor,
            )

    def mark_reconciled(
        self,
        project_id: str,
        task_id: str,
        *,
        task_revision: int,
        initial_run_id: str,
    ) -> StoredProductSubmission:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        if type(task_revision) is not int or not 1 <= task_revision <= _MAX_SIGNED_64:
            raise ProductSubmissionInvalidInput(
                "task_revision must be a positive signed-64-bit integer"
            )
        run_id = self._validate_id(initial_run_id, "initial_run_id")
        with self._transaction(write=True) as connection:
            row = connection.execute(
                "SELECT sequence FROM submissions WHERE project_id=? AND task_id=?",
                (project, task),
            ).fetchone()
            if row is None:
                raise ProductSubmissionConflict("submission Task identity was not found")
            sequence = self._db_int(row[0])
            stored = self._load_row(connection, sequence)
            if stored.receipt.delivery_state == "RECONCILED":
                if (
                    stored.receipt.task_revision == task_revision
                    and stored.receipt.initial_run_id == run_id
                ):
                    return stored
                raise ProductSubmissionConflict(
                    "submission is reconciled to different Task or Run evidence"
                )

            reconciled_at = _timestamp_text(datetime.now(UTC))
            state_sha256 = _delivery_digest(
                project_id=project,
                task_id=task,
                delivery_state="RECONCILED",
                task_revision=task_revision,
                initial_run_id=run_id,
                reconciled_at=reconciled_at,
            )
            connection.execute(
                "UPDATE deliveries SET delivery_state='RECONCILED', task_revision=?, "
                "initial_run_id=?, reconciled_at=?, state_sha256=? "
                "WHERE project_id=? AND task_id=? AND delivery_state='QUEUED'",
                (task_revision, run_id, reconciled_at, state_sha256, project, task),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise ProductSubmissionConflict("submission reconciliation state changed")
            return self._load_row(connection, sequence)

    def _set_options(self, path: Path, timeout: float) -> None:
        if not isinstance(path, Path) or not path.is_absolute():
            raise ProductSubmissionInvalidInput("path must be an absolute Path")
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise ProductSubmissionInvalidInput("timeout is outside the supported range")
        try:
            parent_exists = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable("Product submission database parent is unavailable") from error
        if not parent_exists:
            raise ProductSubmissionInvalidInput("database parent directory must already exist")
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
                    "file is not a Product submission SQLite database"
                ) from error
            raise StorageCorruptionError("Product submission database operation failed") from error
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
                raise StorageCorruptionError("Product submission transaction failed") from error
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _check_state(self, connection: sqlite3.Connection) -> None:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != _APPLICATION_ID or version != _FORMAT_VERSION:
            raise UnsupportedStorageFormat(
                "Product submission database identity or version changed"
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
                "Product submission database schema has unexpected objects"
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
                raise UnsupportedStorageFormat("Product submission database schema is unsupported")

    @staticmethod
    def _validate_metadata(connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute("SELECT key, value FROM metadata").fetchall()
            metadata = {row[0]: row[1] for row in rows}
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("Product submission metadata cannot be read") from error
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat("Product submission database metadata is unsupported")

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
            raise StorageCorruptionError("Product submission head is malformed")
        sequence, record_sha256 = rows[0][3], rows[0][5]
        latest = connection.execute(
            "SELECT sequence FROM submissions ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if sequence == 0:
            if record_sha256 or latest is not None:
                raise StorageCorruptionError("empty Product submission head is inconsistent")
            return 0, ""
        if latest is None or type(latest[0]) is not int or latest[0] != sequence:
            raise StorageCorruptionError("Product submission head does not match the latest record")
        self._load_row(connection, sequence)
        row = connection.execute(
            "SELECT record_sha256 FROM submissions WHERE sequence=?", (sequence,)
        ).fetchone()
        if row is None or row[0] != record_sha256:
            raise StorageCorruptionError("Product submission head digest does not match its record")
        return sequence, record_sha256

    def _load_row(self, connection: sqlite3.Connection, sequence: int) -> StoredProductSubmission:
        row = connection.execute(
            "SELECT typeof(sequence), sequence, typeof(project_id), project_id, "
            "typeof(client_request_id), client_request_id, typeof(task_id), task_id, "
            "typeof(snapshot_id), snapshot_id, typeof(request_json), request_json, "
            "typeof(request_sha256), request_sha256, typeof(recorded_at), recorded_at, "
            "typeof(previous_record_sha256), previous_record_sha256, "
            "typeof(record_sha256), record_sha256 FROM submissions WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("Product submission sequence references a missing row")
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
            or row[18] != "text"
        ):
            raise StorageCorruptionError("Product submission row has invalid storage types")
        (
            _,
            _,
            _,
            project_id,
            _,
            client_request_id,
            _,
            task_id,
            _,
            snapshot_id,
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
                (client_request_id, _MAX_ID_BYTES),
                (task_id, _MAX_ID_BYTES),
                (snapshot_id, _MAX_ID_BYTES),
                (request_sha256, _MAX_SHA256_BYTES),
                (recorded_at, _MAX_TIMESTAMP_BYTES),
                (record_sha256, _MAX_SHA256_BYTES),
            )
            if any(
                not isinstance(value, str) or not 1 <= len(value.encode("utf-8")) <= limit
                for value, limit in sizes
            ):
                raise ValueError("Product submission row has invalid byte sizes")
            if (
                not isinstance(previous_record_sha256, str)
                or len(previous_record_sha256.encode("ascii", "strict")) > _MAX_SHA256_BYTES
            ):
                raise ValueError("Product submission predecessor digest has invalid size")
            if (sequence == 1 and previous_record_sha256 != "") or (
                sequence > 1 and not self._is_digest(previous_record_sha256)
            ):
                raise ValueError("Product submission predecessor digest is malformed")
            request_size = (
                len(request_json.encode("ascii", "strict")) if isinstance(request_json, str) else 0
            )
            if not isinstance(request_json, str) or not 1 <= request_size <= _MAX_REQUEST_BYTES:
                raise ValueError("Product submission request JSON has invalid size or encoding")
            project_id = self._validate_id(project_id, "project_id")
            client_request_id = self._validate_id(client_request_id, "client_request_id")
            task_id = self._validate_id(task_id, "task_id")
            snapshot_id = self._validate_id(snapshot_id, "snapshot_id")
            request = ProductTaskSubmissionRequest.model_validate_json(request_json)
            if request.canonical_request_json != request_json:
                raise ValueError("stored Product request JSON is not canonical")
            expected_request_sha256 = hashlib.sha256(request_json.encode("ascii")).hexdigest()
            if (
                request.project_id != project_id
                or request.client_request_id != client_request_id
                or request_sha256 != expected_request_sha256
            ):
                raise ValueError("stored Product request index does not agree")
            expected_record_sha256 = _record_digest(
                sequence=sequence,
                project_id=project_id,
                client_request_id=client_request_id,
                task_id=task_id,
                snapshot_id=snapshot_id,
                request_json=request_json,
                request_sha256=request_sha256,
                recorded_at=recorded_at,
                previous_record_sha256=previous_record_sha256,
            )
            if record_sha256 != expected_record_sha256:
                raise ValueError("stored Product submission row digest does not match")
            delivery = connection.execute(
                "SELECT typeof(delivery_state), delivery_state, "
                "typeof(task_revision), task_revision, "
                "typeof(initial_run_id), initial_run_id, typeof(reconciled_at), reconciled_at, "
                "typeof(state_sha256), state_sha256, typeof(sequence), sequence FROM deliveries "
                "WHERE project_id=? AND task_id=? LIMIT 1",
                (project_id, task_id),
            ).fetchone()
            if delivery is None or delivery[0] != "text" or delivery[8] != "text":
                raise ValueError("Product submission delivery row is missing or malformed")
            delivery_state = delivery[1]
            task_revision = delivery[3]
            initial_run_id = delivery[5]
            reconciled_at = delivery[7]
            if (
                delivery[10] != "integer"
                or type(delivery[11]) is not int
                or delivery[11] != sequence
            ):
                raise ValueError("Product submission delivery sequence does not match")
            if delivery_state == "QUEUED":
                if any(delivery[index] != "null" for index in (2, 4, 6)) or any(
                    value is not None for value in (task_revision, initial_run_id, reconciled_at)
                ):
                    raise ValueError("queued Product submission contains reconciliation evidence")
            elif delivery_state == "RECONCILED":
                if (
                    delivery[2] != "integer"
                    or type(task_revision) is not int
                    or task_revision <= 0
                    or delivery[4] != "text"
                    or delivery[6] != "text"
                    or not isinstance(initial_run_id, str)
                    or not isinstance(reconciled_at, str)
                ):
                    raise ValueError("reconciled Product submission evidence is malformed")
                self._validate_id(initial_run_id, "initial_run_id")
            else:
                raise ValueError("Product submission delivery state is unsupported")
            expected_state_sha256 = _delivery_digest(
                project_id=project_id,
                task_id=task_id,
                delivery_state=delivery_state,
                task_revision=task_revision,
                initial_run_id=initial_run_id,
                reconciled_at=reconciled_at,
            )
            if delivery[9] != expected_state_sha256:
                raise ValueError("Product submission delivery digest does not match")
            receipt = ProductSubmissionReceipt(
                project_id=project_id,
                client_request_id=client_request_id,
                task_id=task_id,
                snapshot_id=snapshot_id,
                sequence=sequence,
                request_sha256=request_sha256,
                recorded_at=recorded_at,
                delivery_state=delivery_state,
                task_revision=task_revision,
                initial_run_id=initial_run_id,
                reconciled_at=reconciled_at,
            )
            return StoredProductSubmission(request=request, receipt=receipt)
        except (
            ProductSubmissionInvalidInput,
            ValidationError,
            TypeError,
            ValueError,
            UnicodeError,
        ) as error:
            raise StorageCorruptionError(
                "Product submission row is malformed or inconsistent"
            ) from error

    def _new_task_id(self, connection: sqlite3.Connection, project_id: str) -> str:
        for _ in range(8):
            candidate = f"task.submission.{uuid.uuid4().hex}"
            if (
                connection.execute(
                    "SELECT 1 FROM submissions WHERE project_id=? AND task_id=? LIMIT 1",
                    (project_id, candidate),
                ).fetchone()
                is None
            ):
                return candidate
        raise ProductSubmissionConflict("could not allocate an unused Product Task identity")

    @staticmethod
    def _validate_request_json(
        request_json: bytes,
    ) -> tuple[ProductTaskSubmissionRequest, str, str]:
        if type(request_json) is not bytes or not request_json:
            raise ProductSubmissionInvalidInput("request_json must be non-empty JSON bytes")
        if len(request_json) > _MAX_REQUEST_BYTES:
            raise ProductSubmissionInvalidInput("Product submission request exceeds the body limit")
        try:
            request = ProductTaskSubmissionRequest.model_validate_json(request_json)
            canonical = request.canonical_request_json
            if len(canonical.encode("ascii")) > MAX_PRODUCT_SUBMISSION_BYTES:
                raise ValueError("Product submission request exceeds the normalized size limit")
            return request, canonical, hashlib.sha256(canonical.encode("ascii")).hexdigest()
        except (ValidationError, ValueError, TypeError, UnicodeError) as error:
            raise ProductSubmissionInvalidInput("Product submission request is invalid") from error

    @staticmethod
    def _validate_id(value: str, field: str) -> str:
        try:
            if type(value) is not str:
                raise TypeError
            return _OPAQUE_ID.validate_python(value, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductSubmissionInvalidInput(
                f"{field} must be a valid opaque identifier"
            ) from error

    @staticmethod
    def _is_digest(value: str) -> bool:
        return len(value) == 64 and all(character in "0123456789abcdef" for character in value)

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int or not 0 <= value <= _MAX_SIGNED_64:
            raise StorageCorruptionError("Product submission sequence is malformed")
        return value

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        if "not a database" in message:
            raise UnsupportedStorageFormat(
                "file is not a Product submission SQLite database"
            ) from error
        if any(
            token in message
            for token in ("locked", "busy", "full", "readonly", "disk i/o", "unable to open")
        ):
            raise StorageUnavailable("Product submission database is unavailable") from error
        raise StorageCorruptionError("Product submission database operation failed") from error


__all__ = ["SQLiteProductSubmissionStore"]
