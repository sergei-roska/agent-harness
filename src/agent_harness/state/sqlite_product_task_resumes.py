"""Existing-only SQLite persistence for Product Task resume requests and claims."""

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

from agent_harness.contracts import ProductTaskResumeRequest
from agent_harness.contracts.common import OpaqueId
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.product_task_resumes import (
    ProductTaskResumeBaseline,
    ProductTaskResumeClaim,
    ProductTaskResumeClaimEvent,
    ProductTaskResumeClaimEventDraft,
    ProductTaskResumeClaimPage,
    ProductTaskResumeClaimPageCursor,
    ProductTaskResumeConflict,
    ProductTaskResumeInvalidInput,
    ProductTaskResumePage,
    ProductTaskResumePageCursor,
    ProductTaskResumeReceipt,
    ProductTaskResumeStoreFull,
    StoredProductTaskResumeRequest,
)

_FORMAT_ID = "agent-harness-product-task-resumes"
_APPLICATION_ID = 1_096_111_186
_FORMAT_VERSION = 1
_MAX_PAGE_SIZE = 64
_MAX_PAGE_SCAN = 256
_MAX_SIGNED_64 = 2**63 - 1
_MAX_ID_BYTES = 64
_MAX_TIMESTAMP_BYTES = 64
_MAX_SHA256_BYTES = 64
_MAX_REQUEST_BYTES = 512
_MAX_BASELINE_BYTES = 131_072
_MAX_EVENT_BYTES = 4_096
_OPAQUE_ID = TypeAdapter(OpaqueId)
_SCHEMA = {
    "metadata": (
        "CREATE TABLE metadata (key TEXT PRIMARY KEY CHECK(length(CAST(key AS BLOB)) <= 64), "
        "value TEXT NOT NULL CHECK(length(CAST(value AS BLOB)) <= 128))"
    ),
    "head": (
        "CREATE TABLE head (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
        "request_sequence INTEGER NOT NULL CHECK(request_sequence >= 0), "
        "request_sha256 TEXT NOT NULL CHECK(length(CAST(request_sha256 AS BLOB)) IN (0,64)), "
        "claim_sequence INTEGER NOT NULL CHECK(claim_sequence >= 0), "
        "claim_sha256 TEXT NOT NULL CHECK(length(CAST(claim_sha256 AS BLOB)) IN (0,64)), "
        "event_sequence INTEGER NOT NULL CHECK(event_sequence >= 0), "
        "event_sha256 TEXT NOT NULL CHECK(length(CAST(event_sha256 AS BLOB)) IN (0,64)))"
    ),
    "requests": (
        "CREATE TABLE requests (sequence INTEGER PRIMARY KEY CHECK(sequence > 0), "
        "project_id TEXT NOT NULL CHECK(length(CAST(project_id AS BLOB)) BETWEEN 1 AND 64), "
        "task_id TEXT NOT NULL CHECK(length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64), "
        "client_request_id TEXT NOT NULL "
        "CHECK(length(CAST(client_request_id AS BLOB)) BETWEEN 1 AND 64), "
        "request_json TEXT NOT NULL CHECK(length(CAST(request_json AS BLOB)) BETWEEN 1 AND 512), "
        "request_sha256 TEXT NOT NULL CHECK(length(CAST(request_sha256 AS BLOB))=64), "
        "recorded_at TEXT NOT NULL CHECK(length(CAST(recorded_at AS BLOB)) BETWEEN 1 AND 64), "
        "previous_record_sha256 TEXT NOT NULL "
        "CHECK(previous_record_sha256='' OR length(CAST(previous_record_sha256 AS BLOB))=64), "
        "record_sha256 TEXT NOT NULL CHECK(length(CAST(record_sha256 AS BLOB))=64), "
        "UNIQUE(project_id, task_id, client_request_id), "
        "UNIQUE(sequence, project_id, task_id, client_request_id))"
    ),
    "deliveries": (
        "CREATE TABLE deliveries (request_sequence INTEGER PRIMARY KEY "
        "REFERENCES requests(sequence) ON DELETE RESTRICT, "
        "project_id TEXT NOT NULL, task_id TEXT NOT NULL, client_request_id TEXT NOT NULL, "
        "delivery_state TEXT NOT NULL CHECK(delivery_state IN "
        "('QUEUED','DELIVERED','UNRESOLVED')), "
        "latest_claim_sequence INTEGER, latest_claim_event_sequence INTEGER, "
        "state_sha256 TEXT NOT NULL CHECK(length(CAST(state_sha256 AS BLOB))=64), "
        "FOREIGN KEY(request_sequence, project_id, task_id, client_request_id) "
        "REFERENCES requests(sequence, project_id, task_id, client_request_id) ON DELETE RESTRICT, "
        "CHECK((latest_claim_sequence IS NULL AND latest_claim_event_sequence IS NULL) OR "
        "(typeof(latest_claim_sequence)='integer' AND latest_claim_sequence > 0 AND "
        "typeof(latest_claim_event_sequence)='integer' AND latest_claim_event_sequence > 0)))"
    ),
    "claims": (
        "CREATE TABLE claims (sequence INTEGER PRIMARY KEY CHECK(sequence > 0), "
        "claim_id TEXT NOT NULL UNIQUE CHECK(length(CAST(claim_id AS BLOB)) BETWEEN 1 AND 64), "
        "request_sequence INTEGER NOT NULL REFERENCES requests(sequence) ON DELETE RESTRICT, "
        "project_id TEXT NOT NULL, task_id TEXT NOT NULL, client_request_id TEXT NOT NULL, "
        "runtime_id TEXT NOT NULL CHECK(length(CAST(runtime_id AS BLOB)) BETWEEN 1 AND 64), "
        "generation INTEGER NOT NULL CHECK(generation BETWEEN 1 AND 9223372036854775807), "
        "baseline_json TEXT NOT NULL "
        "CHECK(length(CAST(baseline_json AS BLOB)) BETWEEN 1 AND 131072), "
        "baseline_sha256 TEXT NOT NULL CHECK(length(CAST(baseline_sha256 AS BLOB))=64), "
        "recorded_at TEXT NOT NULL CHECK(length(CAST(recorded_at AS BLOB)) BETWEEN 1 AND 64), "
        "previous_record_sha256 TEXT NOT NULL "
        "CHECK(previous_record_sha256='' OR length(CAST(previous_record_sha256 AS BLOB))=64), "
        "record_sha256 TEXT NOT NULL CHECK(length(CAST(record_sha256 AS BLOB))=64), "
        "UNIQUE(sequence, request_sequence), "
        "FOREIGN KEY(request_sequence, project_id, task_id, client_request_id) "
        "REFERENCES requests(sequence, project_id, task_id, client_request_id) ON DELETE RESTRICT)"
    ),
    "claim_events": (
        "CREATE TABLE claim_events (sequence INTEGER PRIMARY KEY CHECK(sequence > 0), "
        "event_id TEXT NOT NULL UNIQUE CHECK(length(CAST(event_id AS BLOB)) BETWEEN 1 AND 64), "
        "request_sequence INTEGER NOT NULL, claim_sequence INTEGER NOT NULL, "
        "event_kind TEXT NOT NULL CHECK(event_kind IN "
        "('ADMITTED','NO_DISPATCH','DELIVERED','UNRESOLVED')), "
        "event_json TEXT NOT NULL "
        "CHECK(length(CAST(event_json AS BLOB)) BETWEEN 1 AND 4096), "
        "previous_event_sha256 TEXT NOT NULL "
        "CHECK(previous_event_sha256='' OR length(CAST(previous_event_sha256 AS BLOB))=64), "
        "event_sha256 TEXT NOT NULL CHECK(length(CAST(event_sha256 AS BLOB))=64), "
        "UNIQUE(claim_sequence, event_kind), "
        "FOREIGN KEY(claim_sequence, request_sequence) "
        "REFERENCES claims(sequence, request_sequence) ON DELETE RESTRICT)"
    ),
}
_INDEXES = {
    "requests_project_sequence": (
        "CREATE INDEX requests_project_sequence ON requests(project_id, sequence)"
    ),
    "queued_project_sequence": (
        "CREATE INDEX queued_project_sequence ON deliveries("
        "project_id, delivery_state, request_sequence)"
    ),
    "claims_request_sequence": (
        "CREATE INDEX claims_request_sequence ON claims(request_sequence, sequence)"
    ),
}
_TRIGGERS = {
    "requests_no_update": (
        "CREATE TRIGGER requests_no_update BEFORE UPDATE ON requests "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume request is immutable'); END"
    ),
    "requests_no_delete": (
        "CREATE TRIGGER requests_no_delete BEFORE DELETE ON requests "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume request is retained'); END"
    ),
    "claims_no_update": (
        "CREATE TRIGGER claims_no_update BEFORE UPDATE ON claims "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume claim is immutable'); END"
    ),
    "claims_no_delete": (
        "CREATE TRIGGER claims_no_delete BEFORE DELETE ON claims "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume claim is retained'); END"
    ),
    "claim_events_no_update": (
        "CREATE TRIGGER claim_events_no_update BEFORE UPDATE ON claim_events "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume event is immutable'); END"
    ),
    "claim_events_no_delete": (
        "CREATE TRIGGER claim_events_no_delete BEFORE DELETE ON claim_events "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume event is retained'); END"
    ),
    "deliveries_no_delete": (
        "CREATE TRIGGER deliveries_no_delete BEFORE DELETE ON deliveries "
        "BEGIN SELECT RAISE(ABORT, 'Product Task resume delivery is retained'); END"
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


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("ascii")).hexdigest()


def _normalize_sql(sql: str) -> str:
    return " ".join(sql.split()).rstrip(";").lower()


def _timestamp_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _request_digest(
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
    return _digest(
        {
            "sequence": sequence,
            "project_id": project_id,
            "task_id": task_id,
            "client_request_id": client_request_id,
            "request_json": request_json,
            "request_sha256": request_sha256,
            "recorded_at": recorded_at,
            "previous_record_sha256": previous_record_sha256,
        }
    )


def _claim_digest(
    *,
    sequence: int,
    claim_id: str,
    request_sequence: int,
    project_id: str,
    task_id: str,
    client_request_id: str,
    runtime_id: str,
    generation: int,
    baseline_json: str,
    baseline_sha256: str,
    recorded_at: str,
    previous_record_sha256: str,
) -> str:
    return _digest(
        {
            "sequence": sequence,
            "claim_id": claim_id,
            "request_sequence": request_sequence,
            "project_id": project_id,
            "task_id": task_id,
            "client_request_id": client_request_id,
            "runtime_id": runtime_id,
            "generation": generation,
            "baseline_json": baseline_json,
            "baseline_sha256": baseline_sha256,
            "recorded_at": recorded_at,
            "previous_record_sha256": previous_record_sha256,
        }
    )


def _event_digest(
    *,
    sequence: int,
    event_id: str,
    request_sequence: int,
    claim_sequence: int,
    event_kind: str,
    event_json: str,
    previous_event_sha256: str,
) -> str:
    return _digest(
        {
            "sequence": sequence,
            "event_id": event_id,
            "request_sequence": request_sequence,
            "claim_sequence": claim_sequence,
            "event_kind": event_kind,
            "event_json": event_json,
            "previous_event_sha256": previous_event_sha256,
        }
    )


def _state_digest(
    *,
    request_sequence: int,
    delivery_state: str,
    latest_claim_sequence: int | None,
    latest_claim_event_sequence: int | None,
) -> str:
    return _digest(
        {
            "request_sequence": request_sequence,
            "delivery_state": delivery_state,
            "latest_claim_sequence": latest_claim_sequence,
            "latest_claim_event_sequence": latest_claim_event_sequence,
        }
    )


class SQLiteProductTaskResumeStore:
    """Existing-file-only Product Task resume store with explicit provisioning."""

    def __init__(self, path: Path, *, timeout: float = 0.05) -> None:
        self._set_options(path, timeout)
        if not self._path.is_file():
            raise StorageUnavailable("Product Task resume database does not exist")
        with self._transaction():
            pass

    @classmethod
    def initialize(cls, path: Path, *, timeout: float = 0.05) -> SQLiteProductTaskResumeStore:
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
                        "Product Task resume database format is unsupported"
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
                    "INSERT INTO head(singleton, request_sequence, request_sha256, "
                    "claim_sequence, claim_sha256, event_sequence, event_sha256) "
                    "VALUES (1, 0, '', 0, '', 0, '')"
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")
                connection.commit()
        except sqlite3.OperationalError as error:
            store._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat(
                    "file is not a Product Task resume SQLite database"
                ) from error
            raise StorageCorruptionError(
                "could not initialize Product Task resume database"
            ) from error
        return cls(path, timeout=timeout)

    def register(self, request_json: bytes) -> StoredProductTaskResumeRequest:
        request, canonical_request, request_sha256 = self._validate_request_json(request_json)
        with self._transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
                "AND client_request_id=?",
                (request.project_id, request.task_id, request.client_request_id),
            ).fetchone()
            if existing is not None:
                stored = self._load_request(connection, self._db_int(existing[0]))
                if stored.request.canonical_request_json == canonical_request:
                    return stored
                raise ProductTaskResumeConflict(
                    "Task resume identity already contains different request data"
                )

            request_head, previous_digest, _, _, _, _ = self._head(connection)
            if request_head >= _MAX_SIGNED_64:
                raise ProductTaskResumeStoreFull("Product Task resume sequence is exhausted")
            sequence = request_head + 1
            recorded_at_value = datetime.now(UTC)
            recorded_at = _timestamp_text(recorded_at_value)
            record_sha256 = _request_digest(
                sequence=sequence,
                project_id=request.project_id,
                task_id=request.task_id,
                client_request_id=request.client_request_id,
                request_json=canonical_request,
                request_sha256=request_sha256,
                recorded_at=recorded_at,
                previous_record_sha256=previous_digest,
            )
            state_sha256 = _state_digest(
                request_sequence=sequence,
                delivery_state="QUEUED",
                latest_claim_sequence=None,
                latest_claim_event_sequence=None,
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
                    recorded_at,
                    previous_digest,
                    record_sha256,
                ),
            )
            connection.execute(
                "INSERT INTO deliveries(request_sequence, project_id, task_id, client_request_id, "
                "delivery_state, latest_claim_sequence, latest_claim_event_sequence, state_sha256) "
                "VALUES (?, ?, ?, ?, 'QUEUED', NULL, NULL, ?)",
                (
                    sequence,
                    request.project_id,
                    request.task_id,
                    request.client_request_id,
                    state_sha256,
                ),
            )
            connection.execute(
                "UPDATE head SET request_sequence=?, request_sha256=? "
                "WHERE singleton=1 AND request_sequence=?",
                (sequence, record_sha256, request_head),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("Product Task resume request head did not advance")
            return self._load_request(connection, sequence)

    def get_by_identity(
        self, project_id: str, task_id: str, client_request_id: str
    ) -> StoredProductTaskResumeRequest | None:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
                "AND client_request_id=?",
                (project, task, request_id),
            ).fetchone()
            return None if row is None else self._load_request(connection, self._db_int(row[0]))

    def list_queued(
        self,
        project_id: str,
        *,
        page_size: int = _MAX_PAGE_SIZE,
        after: ProductTaskResumePageCursor | None = None,
    ) -> ProductTaskResumePage:
        project = self._validate_id(project_id, "project_id")
        if type(page_size) is not int or not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise ProductTaskResumeInvalidInput("page_size must be an integer from 1 through 64")
        cursor: ProductTaskResumePageCursor | None = None
        if after is not None:
            if not isinstance(after, ProductTaskResumePageCursor):
                raise ProductTaskResumeInvalidInput("after must be a ProductTaskResumePageCursor")
            try:
                cursor = ProductTaskResumePageCursor.model_validate_json(after.model_dump_json())
            except (ValidationError, TypeError, ValueError) as error:
                raise ProductTaskResumeInvalidInput("resume request cursor is invalid") from error
            if cursor.project_id != project:
                raise ProductTaskResumeInvalidInput(
                    "resume request cursor belongs to another Project"
                )

        with self._transaction() as connection:
            request_head = self._head(connection)[0]
            if cursor is None:
                after_sequence = 0
                through_sequence = request_head
            else:
                after_sequence = cursor.after_sequence
                through_sequence = cursor.through_sequence
                if through_sequence > request_head:
                    raise ProductTaskResumeInvalidInput(
                        "resume request cursor is ahead of the store"
                    )
            rows = connection.execute(
                "SELECT sequence FROM requests WHERE project_id=? "
                "AND sequence>? AND sequence<=? ORDER BY sequence LIMIT ?",
                (project, after_sequence, through_sequence, _MAX_PAGE_SCAN + 1),
            ).fetchall()
            scanned = rows[:_MAX_PAGE_SCAN]
            queued_items: list[StoredProductTaskResumeRequest] = []
            next_cursor = None
            scan_after = after_sequence
            for row in scanned:
                stored = self._load_request(connection, self._db_int(row[0]))
                scan_after = stored.receipt.sequence
                if stored.receipt.delivery_state == "QUEUED":
                    queued_items.append(stored)
                    if len(queued_items) > page_size:
                        last_returned = queued_items[page_size - 1]
                        next_cursor = ProductTaskResumePageCursor(
                            project_id=project,
                            after_sequence=last_returned.receipt.sequence,
                            through_sequence=through_sequence,
                        )
                        queued_items.pop()
                        break
            if next_cursor is None and len(rows) > _MAX_PAGE_SCAN:
                next_cursor = ProductTaskResumePageCursor(
                    project_id=project,
                    after_sequence=scan_after,
                    through_sequence=through_sequence,
                )
            return ProductTaskResumePage(
                project_id=project,
                items=tuple(queued_items),
                through_sequence=through_sequence,
                next_cursor=next_cursor,
            )

    def admit_claim(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        claim_id: str,
        runtime_id: str,
        generation: int,
        baseline: ProductTaskResumeBaseline,
    ) -> ProductTaskResumeClaim:
        return self._create_claim(
            project_id,
            task_id,
            client_request_id,
            claim_id=claim_id,
            runtime_id=runtime_id,
            generation=generation,
            baseline=baseline,
            first_event=None,
        )

    def record_recovery_delivery(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        claim_id: str,
        runtime_id: str,
        generation: int,
        baseline: ProductTaskResumeBaseline,
        event: ProductTaskResumeClaimEventDraft,
    ) -> ProductTaskResumeClaim:
        normalized_baseline = self._validate_baseline(
            baseline,
            self._validate_id(project_id, "project_id"),
            self._validate_id(task_id, "task_id"),
        )
        normalized_event = self._validate_event(event)
        if (
            normalized_event.event_kind != "DELIVERED"
            or normalized_event.outcome != "RECOVERY_PARKED"
            or normalized_event.task_revision != normalized_baseline.task_revision
            or normalized_event.run_scope != normalized_baseline.run_scope
            or normalized_event.run_revision != normalized_baseline.run_revision
            or normalized_event.evidence_sha256 is None
        ):
            raise ProductTaskResumeInvalidInput(
                "recovery delivery must bind the exact recovered Task and Run baseline"
            )
        return self._create_claim(
            project_id,
            task_id,
            client_request_id,
            claim_id=claim_id,
            runtime_id=runtime_id,
            generation=generation,
            baseline=normalized_baseline,
            first_event=normalized_event,
        )

    def _create_claim(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        claim_id: str,
        runtime_id: str,
        generation: int,
        baseline: ProductTaskResumeBaseline,
        first_event: ProductTaskResumeClaimEventDraft | None,
    ) -> ProductTaskResumeClaim:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        claim = self._validate_id(claim_id, "claim_id")
        runtime = self._validate_id(runtime_id, "runtime_id")
        if type(generation) is not int or not 1 <= generation <= _MAX_SIGNED_64:
            raise ProductTaskResumeInvalidInput(
                "generation must be a positive signed-64-bit integer"
            )
        normalized_baseline = self._validate_baseline(baseline, project, task)
        normalized_first_event = None if first_event is None else self._validate_event(first_event)
        baseline_json = _canonical(normalized_baseline)
        if len(baseline_json.encode("ascii")) > _MAX_BASELINE_BYTES:
            raise ProductTaskResumeInvalidInput("resume claim baseline exceeds its size limit")
        baseline_sha256 = hashlib.sha256(baseline_json.encode("ascii")).hexdigest()

        with self._transaction(write=True) as connection:
            existing = connection.execute(
                "SELECT sequence FROM claims WHERE claim_id=?", (claim,)
            ).fetchone()
            if existing is not None:
                stored_claim = self._load_claim(connection, self._db_int(existing[0]))
                same_claim = (
                    stored_claim.project_id == project
                    and stored_claim.task_id == task
                    and stored_claim.client_request_id == request_id
                    and stored_claim.runtime_id == runtime
                    and stored_claim.generation == generation
                    and stored_claim.baseline == normalized_baseline
                )
                if (
                    same_claim
                    and normalized_first_event is None
                    and stored_claim.events[0].event_kind == "ADMITTED"
                ):
                    return stored_claim
                if (
                    same_claim
                    and normalized_first_event is not None
                    and len(stored_claim.events) == 1
                    and self._event_draft(stored_claim.events[0]) == normalized_first_event
                ):
                    return stored_claim
                raise ProductTaskResumeConflict("claim ID is already bound to different facts")

            stored = self._find_request(connection, project, task, request_id)
            if stored is None:
                raise ProductTaskResumeConflict("resume request identity was not found")
            if stored.receipt.delivery_state != "QUEUED":
                raise ProductTaskResumeConflict("resume request is already terminal")
            if stored.receipt.latest_claim_event_kind == "ADMITTED":
                raise ProductTaskResumeConflict("resume request already has an open claim")
            if stored.receipt.latest_claim_event_kind not in (None, "NO_DISPATCH"):
                raise ProductTaskResumeConflict("resume request cannot admit another claim")

            if normalized_first_event is not None and (
                normalized_first_event.event_kind != "DELIVERED"
                or normalized_first_event.outcome != "RECOVERY_PARKED"
            ):
                raise ProductTaskResumeInvalidInput(
                    "a recovery-only claim requires a RECOVERY_PARKED DELIVERED event"
                )

            _, _, claim_head, claim_previous, event_head, event_previous = self._head(connection)
            if claim_head >= _MAX_SIGNED_64 or event_head >= _MAX_SIGNED_64:
                raise ProductTaskResumeStoreFull("Product Task resume claim sequence is exhausted")
            claim_sequence = claim_head + 1
            event_sequence = event_head + 1
            recorded_at_value = (
                datetime.now(UTC)
                if normalized_first_event is None
                else normalized_first_event.recorded_at
            )
            recorded_at = _timestamp_text(recorded_at_value)
            if event_head:
                prior_event = self._load_event(connection, event_head)
                if recorded_at_value < prior_event.recorded_at:
                    raise ProductTaskResumeInvalidInput(
                        "resume event timestamp precedes the retained event head"
                    )
            claim_record_sha256 = _claim_digest(
                sequence=claim_sequence,
                claim_id=claim,
                request_sequence=stored.receipt.sequence,
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                runtime_id=runtime,
                generation=generation,
                baseline_json=baseline_json,
                baseline_sha256=baseline_sha256,
                recorded_at=recorded_at,
                previous_record_sha256=claim_previous,
            )
            if normalized_first_event is not None:
                stored_event_row = connection.execute(
                    "SELECT 1 FROM claim_events WHERE event_id=?",
                    (normalized_first_event.event_id,),
                ).fetchone()
                if stored_event_row is not None:
                    raise ProductTaskResumeConflict(
                        "claim event ID is already bound to another claim"
                    )
            initial_event = normalized_first_event or ProductTaskResumeClaimEventDraft(
                event_id=f"event.{uuid.uuid4().hex}",
                event_kind="ADMITTED",
                recorded_at=recorded_at_value,
            )
            stored_admitted = self._stored_event(
                initial_event,
                event_sequence,
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                claim_id=claim,
            )
            event_json = _canonical(stored_admitted)
            event_record_sha256 = _event_digest(
                sequence=event_sequence,
                event_id=stored_admitted.event_id,
                request_sequence=stored.receipt.sequence,
                claim_sequence=claim_sequence,
                event_kind=stored_admitted.event_kind,
                event_json=event_json,
                previous_event_sha256=event_previous,
            )
            connection.execute(
                "INSERT INTO claims(sequence, claim_id, request_sequence, project_id, task_id, "
                "client_request_id, runtime_id, generation, baseline_json, baseline_sha256, "
                "recorded_at, previous_record_sha256, record_sha256) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    claim_sequence,
                    claim,
                    stored.receipt.sequence,
                    project,
                    task,
                    request_id,
                    runtime,
                    generation,
                    baseline_json,
                    baseline_sha256,
                    recorded_at,
                    claim_previous,
                    claim_record_sha256,
                ),
            )
            self._insert_event(
                connection,
                sequence=event_sequence,
                event=stored_admitted,
                event_json=event_json,
                request_sequence=stored.receipt.sequence,
                claim_sequence=claim_sequence,
                previous_event_sha256=event_previous,
                event_sha256=event_record_sha256,
            )
            connection.execute(
                "UPDATE head SET claim_sequence=?, claim_sha256=?, event_sequence=?, "
                "event_sha256=? "
                "WHERE singleton=1 AND claim_sequence=? AND event_sequence=?",
                (
                    claim_sequence,
                    claim_record_sha256,
                    event_sequence,
                    event_record_sha256,
                    claim_head,
                    event_head,
                ),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("Product Task resume claim head did not advance")
            self._update_delivery(
                connection,
                request_sequence=stored.receipt.sequence,
                delivery_state=(
                    "QUEUED" if stored_admitted.event_kind == "ADMITTED" else "DELIVERED"
                ),
                claim_sequence=claim_sequence,
                event_sequence=event_sequence,
            )
            return self._load_claim(connection, claim_sequence)

    def record_claim_event(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        claim_id: str,
        event: ProductTaskResumeClaimEventDraft,
    ) -> ProductTaskResumeClaim:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        claim = self._validate_id(claim_id, "claim_id")
        normalized_event = self._validate_event(event)
        if normalized_event.event_kind == "ADMITTED":
            raise ProductTaskResumeInvalidInput("claim completion event cannot be ADMITTED")
        if normalized_event.run_scope is not None and (
            normalized_event.run_scope.project_id != project
            or normalized_event.run_scope.task_id != task
        ):
            raise ProductTaskResumeInvalidInput("claim event Run scope does not match the Task")

        with self._transaction(write=True) as connection:
            event_row = connection.execute(
                "SELECT sequence, claim_sequence FROM claim_events WHERE event_id=?",
                (normalized_event.event_id,),
            ).fetchone()
            if event_row is not None:
                stored_event = self._load_event(connection, self._db_int(event_row[0]))
                claim_record = self._load_claim(connection, self._db_int(event_row[1]))
                if (
                    claim_record.project_id == project
                    and claim_record.task_id == task
                    and claim_record.client_request_id == request_id
                    and claim_record.claim_id == claim
                    and self._event_draft(stored_event) == normalized_event
                ):
                    return claim_record
                raise ProductTaskResumeConflict("claim event ID is bound to different facts")

            claim_row = connection.execute(
                "SELECT sequence FROM claims WHERE claim_id=? AND project_id=? AND task_id=? "
                "AND client_request_id=?",
                (claim, project, task, request_id),
            ).fetchone()
            if claim_row is None:
                raise ProductTaskResumeConflict("resume claim identity was not found")
            claim_sequence = self._db_int(claim_row[0])
            current_claim = self._load_claim(connection, claim_sequence)
            if current_claim.latest_event_kind != "ADMITTED":
                if any(
                    self._event_draft(item) == normalized_event for item in current_claim.events
                ):
                    return current_claim
                raise ProductTaskResumeConflict("resume claim is already settled")
            request_row = self._find_request(connection, project, task, request_id)
            if request_row is None:
                raise StorageCorruptionError("resume claim has no request row")
            request_sequence = request_row.receipt.sequence
            request_head, _, claim_head, _, event_head, event_previous = self._head(connection)
            if event_head >= _MAX_SIGNED_64:
                raise ProductTaskResumeStoreFull("Product Task resume event sequence is exhausted")
            event_sequence = event_head + 1
            stored_event = self._stored_event(
                normalized_event,
                event_sequence,
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                claim_id=claim,
            )
            event_json = _canonical(stored_event)
            event_record_sha256 = _event_digest(
                sequence=event_sequence,
                event_id=stored_event.event_id,
                request_sequence=request_sequence,
                claim_sequence=claim_sequence,
                event_kind=stored_event.event_kind,
                event_json=event_json,
                previous_event_sha256=event_previous,
            )
            self._insert_event(
                connection,
                sequence=event_sequence,
                event=stored_event,
                event_json=event_json,
                request_sequence=request_sequence,
                claim_sequence=claim_sequence,
                previous_event_sha256=event_previous,
                event_sha256=event_record_sha256,
            )
            connection.execute(
                "UPDATE head SET event_sequence=?, event_sha256=? "
                "WHERE singleton=1 AND event_sequence=?",
                (event_sequence, event_record_sha256, event_head),
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("Product Task resume event head did not advance")
            if stored_event.event_kind == "NO_DISPATCH":
                new_state = "QUEUED"
            elif stored_event.event_kind == "DELIVERED":
                new_state = "DELIVERED"
            else:
                new_state = "UNRESOLVED"
            self._update_delivery(
                connection,
                request_sequence=request_sequence,
                delivery_state=new_state,
                claim_sequence=claim_sequence,
                event_sequence=event_sequence,
            )
            return self._load_claim(connection, claim_sequence)

    def get_claim(
        self, project_id: str, task_id: str, client_request_id: str, claim_id: str
    ) -> ProductTaskResumeClaim | None:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        claim = self._validate_id(claim_id, "claim_id")
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT sequence FROM claims WHERE project_id=? AND task_id=? "
                "AND client_request_id=? AND claim_id=?",
                (project, task, request_id, claim),
            ).fetchone()
            return None if row is None else self._load_claim(connection, self._db_int(row[0]))

    def list_claims(
        self,
        project_id: str,
        task_id: str,
        client_request_id: str,
        *,
        page_size: int = _MAX_PAGE_SIZE,
        after: ProductTaskResumeClaimPageCursor | None = None,
    ) -> ProductTaskResumeClaimPage:
        project = self._validate_id(project_id, "project_id")
        task = self._validate_id(task_id, "task_id")
        request_id = self._validate_id(client_request_id, "client_request_id")
        if type(page_size) is not int or not 1 <= page_size <= _MAX_PAGE_SIZE:
            raise ProductTaskResumeInvalidInput("page_size must be an integer from 1 through 64")
        cursor: ProductTaskResumeClaimPageCursor | None = None
        if after is not None:
            if not isinstance(after, ProductTaskResumeClaimPageCursor):
                raise ProductTaskResumeInvalidInput(
                    "after must be a ProductTaskResumeClaimPageCursor"
                )
            try:
                cursor = ProductTaskResumeClaimPageCursor.model_validate_json(
                    after.model_dump_json()
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise ProductTaskResumeInvalidInput("resume claim cursor is invalid") from error
            if (cursor.project_id, cursor.task_id, cursor.client_request_id) != (
                project,
                task,
                request_id,
            ):
                raise ProductTaskResumeInvalidInput(
                    "resume claim cursor belongs to another request"
                )

        with self._transaction() as connection:
            if self._find_request(connection, project, task, request_id) is None:
                return ProductTaskResumeClaimPage(
                    project_id=project,
                    task_id=task,
                    client_request_id=request_id,
                    items=(),
                    through_sequence=0,
                )
            claim_head = self._head(connection)[2]
            if cursor is None:
                after_sequence = 0
                through_sequence = claim_head
            else:
                after_sequence = cursor.after_sequence
                through_sequence = cursor.through_sequence
                if through_sequence > claim_head:
                    raise ProductTaskResumeInvalidInput("resume claim cursor is ahead of the store")
            rows = connection.execute(
                "SELECT sequence FROM claims WHERE project_id=? AND task_id=? "
                "AND client_request_id=? AND sequence>? AND sequence<=? "
                "ORDER BY sequence LIMIT ?",
                (project, task, request_id, after_sequence, through_sequence, page_size + 1),
            ).fetchall()
            selected = rows[:page_size]
            items = tuple(self._load_claim(connection, self._db_int(row[0])) for row in selected)
            next_cursor = None
            if len(rows) > page_size and selected:
                next_cursor = ProductTaskResumeClaimPageCursor(
                    project_id=project,
                    task_id=task,
                    client_request_id=request_id,
                    after_sequence=items[-1].sequence,
                    through_sequence=through_sequence,
                )
            return ProductTaskResumeClaimPage(
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                items=items,
                through_sequence=through_sequence,
                next_cursor=next_cursor,
            )

    def _set_options(self, path: Path, timeout: float) -> None:
        if not isinstance(path, Path) or not path.is_absolute():
            raise ProductTaskResumeInvalidInput("path must be an absolute Path")
        if type(timeout) not in (int, float) or not 0 < timeout <= 30 or not math.isfinite(timeout):
            raise ProductTaskResumeInvalidInput("timeout is outside the supported range")
        try:
            parent_exists = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable(
                "Product Task resume database parent is unavailable"
            ) from error
        if not parent_exists:
            raise ProductTaskResumeInvalidInput("database parent directory must already exist")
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
                    "file is not a Product Task resume SQLite database"
                ) from error
            raise StorageCorruptionError("Product Task resume database operation failed") from error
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
                raise StorageCorruptionError("Product Task resume transaction failed") from error
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _check_state(self, connection: sqlite3.Connection) -> None:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != _APPLICATION_ID or version != _FORMAT_VERSION:
            raise UnsupportedStorageFormat(
                "Product Task resume database identity or version changed"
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
                "Product Task resume database schema has unexpected objects"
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
                raise UnsupportedStorageFormat("Product Task resume database schema is unsupported")

    @staticmethod
    def _validate_metadata(connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute("SELECT key, value FROM metadata").fetchall()
            metadata = {row[0]: row[1] for row in rows}
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("Product Task resume metadata cannot be read") from error
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat("Product Task resume metadata is unsupported")

    def _head(self, connection: sqlite3.Connection) -> tuple[int, str, int, str, int, str]:
        rows = connection.execute(
            "SELECT typeof(singleton), singleton, typeof(request_sequence), request_sequence, "
            "typeof(request_sha256), request_sha256, typeof(claim_sequence), claim_sequence, "
            "typeof(claim_sha256), claim_sha256, typeof(event_sequence), event_sequence, "
            "typeof(event_sha256), event_sha256 FROM head LIMIT 2"
        ).fetchall()
        if (
            len(rows) != 1
            or rows[0][0] != "integer"
            or type(rows[0][1]) is not int
            or rows[0][1] != 1
            or any(rows[0][index] != "integer" for index in (2, 6, 10))
            or any(type(rows[0][index]) is not int for index in (3, 7, 11))
            or any(not 0 <= rows[0][index] <= _MAX_SIGNED_64 for index in (3, 7, 11))
            or any(rows[0][index] != "text" for index in (4, 8, 12))
            or any(type(rows[0][index]) is not str for index in (5, 9, 13))
        ):
            raise StorageCorruptionError("Product Task resume head is malformed")
        values = (rows[0][3], rows[0][5], rows[0][7], rows[0][9], rows[0][11], rows[0][13])
        for sequence, digest, table, column, loader in (
            (values[0], values[1], "requests", "sequence", self._load_request),
            (values[2], values[3], "claims", "sequence", self._load_claim),
            (values[4], values[5], "claim_events", "sequence", self._load_event),
        ):
            latest = connection.execute(
                f"SELECT {column} FROM {table} ORDER BY {column} DESC LIMIT 1"
            ).fetchone()
            if sequence == 0:
                if digest or latest is not None:
                    raise StorageCorruptionError("empty Product Task resume head is inconsistent")
            else:
                if latest is None or type(latest[0]) is not int or latest[0] != sequence:
                    raise StorageCorruptionError("Product Task resume head misses its latest row")
                loader(connection, sequence)
                hash_column = {
                    "requests": "record_sha256",
                    "claims": "record_sha256",
                    "claim_events": "event_sha256",
                }[table]
                hashed = connection.execute(
                    f"SELECT {hash_column} FROM {table} WHERE {column}=?", (sequence,)
                ).fetchone()
                if hashed is None or hashed[0] != digest:
                    raise StorageCorruptionError("Product Task resume head digest is inconsistent")
        return values

    def _load_request(
        self, connection: sqlite3.Connection, sequence: int
    ) -> StoredProductTaskResumeRequest:
        row = connection.execute(
            "SELECT typeof(sequence), sequence, typeof(project_id), project_id, "
            "typeof(task_id), task_id, typeof(client_request_id), client_request_id, "
            "typeof(request_json), request_json, typeof(request_sha256), request_sha256, "
            "typeof(recorded_at), recorded_at, typeof(previous_record_sha256), "
            "previous_record_sha256, typeof(record_sha256), record_sha256 "
            "FROM requests WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None or any(row[index] != "text" for index in (2, 4, 6, 8, 10, 12, 14, 16)):
            raise StorageCorruptionError("Product Task resume request row is malformed")
        if row[0] != "integer" or type(row[1]) is not int or row[1] != sequence:
            raise StorageCorruptionError("Product Task resume request sequence is malformed")
        try:
            project, task, request_id = (
                self._validate_id(row[3], "project_id"),
                self._validate_id(row[5], "task_id"),
                self._validate_id(row[7], "client_request_id"),
            )
            request_json = row[9]
            if (
                not isinstance(request_json, str)
                or len(request_json.encode("ascii", "strict")) > _MAX_REQUEST_BYTES
            ):
                raise ValueError("resume request JSON size or encoding is invalid")
            request = ProductTaskResumeRequest.model_validate_json(request_json)
            if request.canonical_request_json != request_json or (
                request.project_id,
                request.task_id,
                request.client_request_id,
            ) != (project, task, request_id):
                raise ValueError("resume request JSON does not match its stored identity")
            request_sha256 = hashlib.sha256(request_json.encode("ascii")).hexdigest()
            if row[11] != request_sha256:
                raise ValueError("resume request digest does not match")
            previous = row[15]
            if (
                not isinstance(previous, str)
                or (sequence == 1 and previous != "")
                or (sequence > 1 and not self._is_digest(previous))
            ):
                raise ValueError("resume request predecessor digest is malformed")
            expected = _request_digest(
                sequence=sequence,
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                request_json=request_json,
                request_sha256=request_sha256,
                recorded_at=row[13],
                previous_record_sha256=previous,
            )
            if row[17] != expected:
                raise ValueError("resume request row digest does not match")
            delivery_identity = connection.execute(
                "SELECT typeof(project_id), project_id, typeof(task_id), task_id, "
                "typeof(client_request_id), client_request_id FROM deliveries "
                "WHERE request_sequence=? LIMIT 1",
                (sequence,),
            ).fetchone()
            if delivery_identity is None or any(
                delivery_identity[index] != "text" for index in (0, 2, 4)
            ):
                raise ValueError("resume delivery identity is missing or malformed")
            if (
                self._validate_id(delivery_identity[1], "project_id"),
                self._validate_id(delivery_identity[3], "task_id"),
                self._validate_id(delivery_identity[5], "client_request_id"),
            ) != (project, task, request_id):
                raise ValueError("resume delivery identity does not match its request")
            delivery = connection.execute(
                "SELECT typeof(delivery_state), delivery_state, "
                "typeof(latest_claim_sequence), latest_claim_sequence, "
                "typeof(latest_claim_event_sequence), latest_claim_event_sequence, "
                "typeof(state_sha256), state_sha256 FROM deliveries "
                "WHERE request_sequence=? LIMIT 1",
                (sequence,),
            ).fetchone()
            if delivery is None or delivery[0] != "text" or delivery[6] != "text":
                raise ValueError("resume delivery projection is missing or malformed")
            state = delivery[1]
            claim_sequence = delivery[3]
            event_sequence = delivery[5]
            if state not in {"QUEUED", "DELIVERED", "UNRESOLVED"}:
                raise ValueError("resume delivery state is unsupported")
            if (delivery[2] == "null") != (claim_sequence is None) or (delivery[4] == "null") != (
                event_sequence is None
            ):
                raise ValueError("resume claim projection types are malformed")
            if (claim_sequence is None) != (event_sequence is None):
                raise ValueError("resume claim projection is incomplete")
            claim_id = None
            latest_kind = None
            if claim_sequence is not None:
                if type(claim_sequence) is not int or type(event_sequence) is not int:
                    raise ValueError("resume claim projection sequences are malformed")
                latest_claim = connection.execute(
                    "SELECT sequence FROM claims WHERE request_sequence=? "
                    "ORDER BY sequence DESC LIMIT 1",
                    (sequence,),
                ).fetchone()
                if latest_claim is None or latest_claim[0] != claim_sequence:
                    raise ValueError("resume projection does not identify its latest claim")
                claim = self._load_claim(connection, claim_sequence)
                if claim.sequence <= 0 or (
                    claim.project_id,
                    claim.task_id,
                    claim.client_request_id,
                ) != (project, task, request_id):
                    raise ValueError("resume claim projection identity does not match")
                latest_event = self._load_event(
                    connection,
                    event_sequence,
                    project_id=project,
                    task_id=task,
                    client_request_id=request_id,
                    claim_id=claim.claim_id,
                )
                if latest_event != claim.events[-1]:
                    raise ValueError("resume delivery event does not match its latest claim")
                claim_id = claim.claim_id
                latest_kind = latest_event.event_kind
            elif (
                connection.execute(
                    "SELECT 1 FROM claims WHERE request_sequence=? LIMIT 1", (sequence,)
                ).fetchone()
                is not None
            ):
                raise ValueError("resume delivery projection omits an existing claim")
            state_digest = _state_digest(
                request_sequence=sequence,
                delivery_state=state,
                latest_claim_sequence=claim_sequence,
                latest_claim_event_sequence=event_sequence,
            )
            if delivery[7] != state_digest:
                raise ValueError("resume delivery state digest does not match")
            receipt = ProductTaskResumeReceipt(
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                sequence=sequence,
                request_sha256=request_sha256,
                recorded_at=row[13],
                delivery_state=state,
                latest_claim_id=claim_id,
                latest_claim_event_kind=latest_kind,
            )
            return StoredProductTaskResumeRequest(request=request, receipt=receipt)
        except (
            ProductTaskResumeInvalidInput,
            ValidationError,
            TypeError,
            ValueError,
            UnicodeError,
        ) as error:
            raise StorageCorruptionError(
                "Product Task resume request row is inconsistent"
            ) from error

    def _load_claim(self, connection: sqlite3.Connection, sequence: int) -> ProductTaskResumeClaim:
        row = connection.execute(
            "SELECT typeof(sequence), sequence, typeof(claim_id), claim_id, "
            "typeof(request_sequence), request_sequence, typeof(project_id), project_id, "
            "typeof(task_id), task_id, typeof(client_request_id), client_request_id, "
            "typeof(runtime_id), runtime_id, typeof(generation), generation, "
            "typeof(baseline_json), baseline_json, typeof(baseline_sha256), baseline_sha256, "
            "typeof(recorded_at), recorded_at, typeof(previous_record_sha256), "
            "previous_record_sha256, typeof(record_sha256), record_sha256 "
            "FROM claims WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None or any(
            row[index] != "text" for index in (2, 6, 8, 10, 12, 16, 18, 20, 22, 24)
        ):
            raise StorageCorruptionError("Product Task resume claim row is malformed")
        if (
            row[0] != "integer"
            or type(row[1]) is not int
            or row[1] != sequence
            or row[4] != "integer"
            or type(row[5]) is not int
            or row[14] != "integer"
            or type(row[15]) is not int
        ):
            raise StorageCorruptionError("Product Task resume claim integers are malformed")
        try:
            claim_id = self._validate_id(row[3], "claim_id")
            request_sequence = self._db_int(row[5])
            project, task, request_id = (
                self._validate_id(row[7], "project_id"),
                self._validate_id(row[9], "task_id"),
                self._validate_id(row[11], "client_request_id"),
            )
            runtime = self._validate_id(row[13], "runtime_id")
            generation = self._db_int(row[15])
            baseline_json = row[17]
            if (
                not isinstance(baseline_json, str)
                or len(baseline_json.encode("ascii", "strict")) > _MAX_BASELINE_BYTES
            ):
                raise ValueError("resume baseline size or encoding is invalid")
            baseline = ProductTaskResumeBaseline.model_validate_json(baseline_json)
            if _canonical(baseline) != baseline_json:
                raise ValueError("resume baseline is not canonical")
            baseline_sha256 = hashlib.sha256(baseline_json.encode("ascii")).hexdigest()
            if row[19] != baseline_sha256:
                raise ValueError("resume baseline digest does not match")
            request_identity = connection.execute(
                "SELECT project_id, task_id, client_request_id FROM requests WHERE sequence=?",
                (request_sequence,),
            ).fetchone()
            if request_identity is None or tuple(request_identity) != (project, task, request_id):
                raise ValueError("resume claim does not match its request identity")
            previous = row[23]
            if (
                not isinstance(previous, str)
                or (sequence == 1 and previous != "")
                or (sequence > 1 and not self._is_digest(previous))
            ):
                raise ValueError("resume claim predecessor digest is malformed")
            expected = _claim_digest(
                sequence=sequence,
                claim_id=claim_id,
                request_sequence=request_sequence,
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                runtime_id=runtime,
                generation=generation,
                baseline_json=baseline_json,
                baseline_sha256=baseline_sha256,
                recorded_at=row[21],
                previous_record_sha256=previous,
            )
            if row[25] != expected:
                raise ValueError("resume claim digest does not match")
            event_rows = connection.execute(
                "SELECT sequence FROM claim_events WHERE claim_sequence=? "
                "ORDER BY sequence LIMIT 3",
                (sequence,),
            ).fetchall()
            events = tuple(
                self._load_event(
                    connection,
                    self._db_int(item[0]),
                    project_id=project,
                    task_id=task,
                    client_request_id=request_id,
                    claim_id=claim_id,
                )
                for item in event_rows
            )
            return ProductTaskResumeClaim(
                project_id=project,
                task_id=task,
                client_request_id=request_id,
                claim_id=claim_id,
                runtime_id=runtime,
                generation=generation,
                sequence=sequence,
                baseline=baseline,
                baseline_sha256=baseline_sha256,
                recorded_at=row[21],
                events=events,
            )
        except (
            ProductTaskResumeInvalidInput,
            ValidationError,
            TypeError,
            ValueError,
            UnicodeError,
        ) as error:
            raise StorageCorruptionError("Product Task resume claim row is inconsistent") from error

    def _load_event(
        self,
        connection: sqlite3.Connection,
        sequence: int,
        *,
        project_id: str | None = None,
        task_id: str | None = None,
        client_request_id: str | None = None,
        claim_id: str | None = None,
    ) -> ProductTaskResumeClaimEvent:
        row = connection.execute(
            "SELECT typeof(sequence), sequence, typeof(event_id), event_id, "
            "typeof(request_sequence), request_sequence, typeof(claim_sequence), claim_sequence, "
            "typeof(event_kind), event_kind, typeof(event_json), event_json, "
            "typeof(previous_event_sha256), previous_event_sha256, "
            "typeof(event_sha256), event_sha256 FROM claim_events WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None or any(row[index] != "text" for index in (2, 8, 10, 12, 14)):
            raise StorageCorruptionError("Product Task resume event row is malformed")
        if (
            row[0] != "integer"
            or type(row[1]) is not int
            or row[1] != sequence
            or row[4] != "integer"
            or type(row[5]) is not int
            or row[6] != "integer"
            or type(row[7]) is not int
        ):
            raise StorageCorruptionError("Product Task resume event sequence is malformed")
        try:
            event_id = self._validate_id(row[3], "event_id")
            event_json = row[11]
            if (
                not isinstance(event_json, str)
                or len(event_json.encode("ascii", "strict")) > _MAX_EVENT_BYTES
            ):
                raise ValueError("resume event size or encoding is invalid")
            event = ProductTaskResumeClaimEvent.model_validate_json(event_json)
            if (
                event.sequence != sequence
                or event.event_id != event_id
                or event.event_kind != row[9]
            ):
                raise ValueError("resume event identity does not match its index")
            expected_identity = (project_id, task_id, client_request_id, claim_id)
            if (
                any(value is not None for value in expected_identity)
                and (
                    event.project_id,
                    event.task_id,
                    event.client_request_id,
                    event.claim_id,
                )
                != expected_identity
            ):
                raise ValueError("resume event scope does not match its claim")
            claim_identity = connection.execute(
                "SELECT request_sequence, project_id, task_id, client_request_id, claim_id "
                "FROM claims WHERE sequence=? LIMIT 1",
                (self._db_int(row[7]),),
            ).fetchone()
            if claim_identity is None or claim_identity[0] != row[5]:
                raise ValueError("resume event is not linked to its claim request")
            stored_identity = (
                self._validate_id(claim_identity[1], "project_id"),
                self._validate_id(claim_identity[2], "task_id"),
                self._validate_id(claim_identity[3], "client_request_id"),
                self._validate_id(claim_identity[4], "claim_id"),
            )
            if (
                event.project_id,
                event.task_id,
                event.client_request_id,
                event.claim_id,
            ) != stored_identity:
                raise ValueError("resume event JSON scope does not match its claim row")
            if _canonical(event) != event_json:
                raise ValueError("resume event JSON is not canonical")
            previous = row[13]
            if (
                not isinstance(previous, str)
                or (sequence == 1 and previous != "")
                or (sequence > 1 and not self._is_digest(previous))
            ):
                raise ValueError("resume event predecessor digest is malformed")
            expected = _event_digest(
                sequence=sequence,
                event_id=event_id,
                request_sequence=self._db_int(row[5]),
                claim_sequence=self._db_int(row[7]),
                event_kind=event.event_kind,
                event_json=event_json,
                previous_event_sha256=previous,
            )
            if row[15] != expected:
                raise ValueError("resume event digest does not match")
            return event
        except (
            ProductTaskResumeInvalidInput,
            ValidationError,
            TypeError,
            ValueError,
            UnicodeError,
        ) as error:
            raise StorageCorruptionError("Product Task resume event row is inconsistent") from error

    def _insert_event(
        self,
        connection: sqlite3.Connection,
        *,
        sequence: int,
        event: ProductTaskResumeClaimEvent,
        event_json: str,
        request_sequence: int,
        claim_sequence: int,
        previous_event_sha256: str,
        event_sha256: str,
    ) -> None:
        connection.execute(
            "INSERT INTO claim_events(sequence, event_id, request_sequence, claim_sequence, "
            "event_kind, event_json, previous_event_sha256, event_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sequence,
                event.event_id,
                request_sequence,
                claim_sequence,
                event.event_kind,
                event_json,
                previous_event_sha256,
                event_sha256,
            ),
        )

    def _update_delivery(
        self,
        connection: sqlite3.Connection,
        *,
        request_sequence: int,
        delivery_state: str,
        claim_sequence: int,
        event_sequence: int,
    ) -> None:
        state_sha256 = _state_digest(
            request_sequence=request_sequence,
            delivery_state=delivery_state,
            latest_claim_sequence=claim_sequence,
            latest_claim_event_sequence=event_sequence,
        )
        connection.execute(
            "UPDATE deliveries SET delivery_state=?, latest_claim_sequence=?, "
            "latest_claim_event_sequence=?, state_sha256=? WHERE request_sequence=?",
            (delivery_state, claim_sequence, event_sequence, state_sha256, request_sequence),
        )
        if connection.execute("SELECT changes()").fetchone()[0] != 1:
            raise StorageCorruptionError("Product Task resume delivery projection did not update")

    def _find_request(
        self, connection: sqlite3.Connection, project_id: str, task_id: str, request_id: str
    ) -> StoredProductTaskResumeRequest | None:
        row = connection.execute(
            "SELECT sequence FROM requests WHERE project_id=? AND task_id=? "
            "AND client_request_id=?",
            (project_id, task_id, request_id),
        ).fetchone()
        return None if row is None else self._load_request(connection, self._db_int(row[0]))

    def _validate_baseline(
        self, baseline: ProductTaskResumeBaseline, project_id: str, task_id: str
    ) -> ProductTaskResumeBaseline:
        if not isinstance(baseline, ProductTaskResumeBaseline):
            raise ProductTaskResumeInvalidInput("baseline must be a ProductTaskResumeBaseline")
        try:
            normalized = ProductTaskResumeBaseline.model_validate_json(baseline.model_dump_json())
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskResumeInvalidInput("resume baseline is invalid") from error
        if normalized.run_scope is not None and (
            normalized.run_scope.project_id != project_id or normalized.run_scope.task_id != task_id
        ):
            raise ProductTaskResumeInvalidInput("resume baseline Run does not match its Task")
        return normalized

    @staticmethod
    def _validate_event(
        event: ProductTaskResumeClaimEventDraft,
    ) -> ProductTaskResumeClaimEventDraft:
        if not isinstance(event, ProductTaskResumeClaimEventDraft):
            raise ProductTaskResumeInvalidInput("event must be a ProductTaskResumeClaimEventDraft")
        try:
            return ProductTaskResumeClaimEventDraft.model_validate_json(event.model_dump_json())
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskResumeInvalidInput("resume claim event is invalid") from error

    @staticmethod
    def _stored_event(
        event: ProductTaskResumeClaimEventDraft,
        sequence: int,
        *,
        project_id: str,
        task_id: str,
        client_request_id: str,
        claim_id: str,
    ) -> ProductTaskResumeClaimEvent:
        return ProductTaskResumeClaimEvent.model_validate(
            {
                **event.model_dump(mode="python", warnings=False),
                "sequence": sequence,
                "project_id": project_id,
                "task_id": task_id,
                "client_request_id": client_request_id,
                "claim_id": claim_id,
            }
        )

    @staticmethod
    def _event_draft(event: ProductTaskResumeClaimEvent) -> ProductTaskResumeClaimEventDraft:
        data = event.model_dump(mode="python", warnings=False)
        for field in (
            "sequence",
            "project_id",
            "task_id",
            "client_request_id",
            "claim_id",
        ):
            data.pop(field)
        return ProductTaskResumeClaimEventDraft.model_validate(data)

    @staticmethod
    def _validate_request_json(
        request_json: bytes,
    ) -> tuple[ProductTaskResumeRequest, str, str]:
        if type(request_json) is not bytes or not request_json:
            raise ProductTaskResumeInvalidInput("request_json must be non-empty JSON bytes")
        if len(request_json) > _MAX_REQUEST_BYTES:
            raise ProductTaskResumeInvalidInput(
                "Product Task resume request exceeds the body limit"
            )
        try:
            request = ProductTaskResumeRequest.model_validate_json(request_json)
            canonical = request.canonical_request_json
            if len(canonical.encode("ascii")) > _MAX_REQUEST_BYTES:
                raise ValueError("Product Task resume request exceeds normalized size limit")
            return request, canonical, hashlib.sha256(canonical.encode("ascii")).hexdigest()
        except (ValidationError, ValueError, TypeError, UnicodeError) as error:
            raise ProductTaskResumeInvalidInput("Product Task resume request is invalid") from error

    @staticmethod
    def _validate_id(value: str, field: str) -> str:
        try:
            if type(value) is not str:
                raise TypeError
            return _OPAQUE_ID.validate_python(value, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskResumeInvalidInput(
                f"{field} must be a valid opaque identifier"
            ) from error

    @staticmethod
    def _is_digest(value: str) -> bool:
        return len(value) == 64 and all(character in "0123456789abcdef" for character in value)

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int or not 0 <= value <= _MAX_SIGNED_64:
            raise StorageCorruptionError("Product Task resume sequence is malformed")
        return value

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        if "not a database" in message:
            raise UnsupportedStorageFormat(
                "file is not a Product Task resume SQLite database"
            ) from error
        if any(
            token in message
            for token in ("locked", "busy", "full", "readonly", "disk i/o", "unable to open")
        ):
            raise StorageUnavailable("Product Task resume database is unavailable") from error
        raise StorageCorruptionError("Product Task resume database operation failed") from error


__all__ = ["SQLiteProductTaskResumeStore"]
