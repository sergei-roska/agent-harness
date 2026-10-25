"""Standalone SQLite retention for immutable fixture dispatch-intent claims."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.state.dispatch import (
    DispatchIntentConflict,
    DispatchIntentInvalidInput,
    DispatchIntentStoreFull,
    FixtureDispatchIntent,
    FixtureDispatchIntentCursor,
    FixtureDispatchIntentPage,
    FixtureDispatchIntentReceipt,
    FixtureDispatchIntentSummary,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-fixture-dispatch-intents"
_APP_ID = 1096111181
_VERSION = 1
_MODE = "FIXTURE_DISPATCH"
_MAX_SEQUENCE = 1024
_MAX_INTENT = 65_536
_MAX_RECEIPT = 8192
_ID = TypeAdapter(OpaqueId)
_TABLES = {"intent_metadata", "intent_head", "dispatch_intents"}
_SCHEMA = {
    "intent_metadata": (
        "CREATE TABLE intent_metadata (key TEXT PRIMARY KEY CHECK(typeof(key)='text' "
        "AND length(CAST(key AS BLOB)) BETWEEN 1 AND 32), value TEXT NOT NULL "
        "CHECK(typeof(value)='text' AND length(CAST(value AS BLOB)) BETWEEN 1 AND 64))"
    ),
    "intent_head": (
        "CREATE TABLE intent_head (singleton INTEGER PRIMARY KEY CHECK(typeof(singleton)='integer' "
        "AND singleton=1), sequence INTEGER NOT NULL CHECK(typeof(sequence)='integer' "
        "AND sequence BETWEEN 0 AND 1024))"
    ),
    "dispatch_intents": (
        """CREATE TABLE dispatch_intents (
        sequence INTEGER PRIMARY KEY CHECK(typeof(sequence)='integer' AND sequence BETWEEN 1
        AND 1024),
        intent_id TEXT NOT NULL UNIQUE CHECK(typeof(intent_id)='text' AND length(CAST(intent_id
        AS BLOB)) BETWEEN 1 AND 64),
        submission_id TEXT NOT NULL UNIQUE CHECK(typeof(submission_id)='text' AND
        length(CAST(submission_id AS BLOB)) BETWEEN 1 AND 64),
        project_id TEXT NOT NULL CHECK(typeof(project_id)='text' AND length(CAST(project_id AS
        BLOB)) BETWEEN 1 AND 64),
        task_id TEXT NOT NULL CHECK(typeof(task_id)='text' AND length(CAST(task_id AS BLOB))
        BETWEEN 1 AND 64),
        run_id TEXT NOT NULL CHECK(typeof(run_id)='text' AND length(CAST(run_id AS BLOB))
        BETWEEN 1 AND 64),
        owner_generation INTEGER NOT NULL CHECK(typeof(owner_generation)='integer' AND
        owner_generation BETWEEN 1 AND 9223372036854775807),
        requested_at TEXT NOT NULL CHECK(typeof(requested_at)='text' AND
        length(CAST(requested_at AS BLOB)) BETWEEN 1 AND 40),
        recorded_at TEXT NOT NULL CHECK(typeof(recorded_at)='text' AND length(CAST(recorded_at
        AS BLOB)) BETWEEN 1 AND 40),
        spec_sha256 TEXT NOT NULL CHECK(typeof(spec_sha256)='text' AND length(CAST(spec_sha256
        AS BLOB))=64),
        history_sha256 TEXT NOT NULL CHECK(typeof(history_sha256)='text' AND
        length(CAST(history_sha256 AS BLOB))=64),
        intent_sha256 TEXT NOT NULL CHECK(typeof(intent_sha256)='text' AND
        length(CAST(intent_sha256 AS BLOB))=64),
        intent_json TEXT NOT NULL CHECK(typeof(intent_json)='text' AND length(CAST(intent_json
        AS BLOB)) BETWEEN 1 AND 65536),
        receipt_json TEXT NOT NULL CHECK(typeof(receipt_json)='text' AND
        length(CAST(receipt_json AS BLOB)) BETWEEN 1 AND 8192),
        index_sha256 TEXT NOT NULL CHECK(typeof(index_sha256)='text' AND
        length(CAST(index_sha256 AS BLOB))=64),
        UNIQUE(project_id, task_id))"""
    ),
}
_COLUMNS = {
    "intent_metadata": ("key", "value"),
    "intent_head": ("singleton", "sequence"),
    "dispatch_intents": (
        "sequence",
        "intent_id",
        "submission_id",
        "project_id",
        "task_id",
        "run_id",
        "owner_generation",
        "requested_at",
        "recorded_at",
        "spec_sha256",
        "history_sha256",
        "intent_sha256",
        "intent_json",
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


def _timestamp(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("timestamp is not text")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp is not aware")
    normalized = parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if normalized != value:
        raise ValueError("timestamp is not canonical UTC")
    return value


class SQLiteFixtureDispatchIntentStore:
    """Persist original dispatch-intent claims and their first receipts."""

    def __init__(
        self,
        path: Path,
        runtime_id: str,
        *,
        timeout: float = 0.05,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not isinstance(path, Path):
            raise DispatchIntentInvalidInput("path must be an explicit Path")
        self._runtime_id = self._validate_id(runtime_id)
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise DispatchIntentInvalidInput("timeout is outside the supported range")
        if not math.isfinite(timeout):
            raise DispatchIntentInvalidInput("timeout is outside the supported range")
        if not callable(clock):
            raise DispatchIntentInvalidInput("clock must be callable")
        self._path = path
        self._timeout = float(timeout)
        self._clock = clock
        try:
            parent_is_directory = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable("intent database parent is unavailable") from error
        if not parent_is_directory:
            raise DispatchIntentInvalidInput("database parent directory must already exist")
        self._initialize()

    def register(self, intent: FixtureDispatchIntent) -> StoredFixtureDispatchIntent:
        normalized = self._validate_intent(intent)
        if normalized.owner_identity.runtime_id != self._runtime_id:
            raise DispatchIntentConflict("intent Runtime does not match this store")
        intent_json = _canonical(normalized)
        if len(intent_json.encode("ascii")) > _MAX_INTENT:
            raise DispatchIntentInvalidInput("intent exceeds the store size limit")
        digest = hashlib.sha256(intent_json.encode("ascii")).hexdigest()
        scope = normalized.submission_receipt.scope
        submission_id = normalized.submission_receipt.submission_id
        with self._transaction(write=True) as connection:
            head, index_rows = self._check_state(connection)
            existing = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE intent_id=? LIMIT 1",
                (normalized.intent_id,),
            ).fetchone()
            if existing is not None:
                stored = self._load_row(connection, self._db_int(existing[0]))
                if _canonical(stored.intent) == intent_json:
                    return stored
                raise DispatchIntentConflict("intent identity already contains different data")
            occupied = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE project_id=? AND task_id=? LIMIT 1",
                (scope.project_id, scope.task_id),
            ).fetchone()
            if occupied is not None:
                self._load_row(connection, self._db_int(occupied[0]))
                raise DispatchIntentConflict("Project and Task already have an intent")
            occupied = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE submission_id=? LIMIT 1",
                (submission_id,),
            ).fetchone()
            if occupied is not None:
                self._load_row(connection, self._db_int(occupied[0]))
                raise DispatchIntentConflict("submission already has an intent")
            if head >= _MAX_SEQUENCE:
                raise DispatchIntentStoreFull("dispatch-intent store has reached capacity")
            try:
                observed = self._clock()
                if (
                    not isinstance(observed, datetime)
                    or observed.tzinfo is None
                    or observed.utcoffset() is None
                ):
                    raise ValueError("clock must return an aware datetime")
                observed = observed.astimezone(UTC)
                if index_rows and observed < datetime.fromisoformat(
                    str(index_rows[-1]["recorded_at"]).replace("Z", "+00:00")
                ):
                    raise ValueError("clock moved backwards")
                recorded_at = observed
            except Exception as error:
                raise StorageUnavailable("intent store clock is invalid or unavailable") from error
            sequence = head + 1
            receipt = FixtureDispatchIntentReceipt(
                runtime_id=self._runtime_id,
                intent_id=normalized.intent_id,
                submission_id=submission_id,
                scope=scope,
                intent_sha256=digest,
                sequence=sequence,
                recorded_at=recorded_at,
            )
            stored = StoredFixtureDispatchIntent(intent=normalized, receipt=receipt)
            receipt_json = _canonical(receipt)
            if len(receipt_json.encode("ascii")) > _MAX_RECEIPT:
                raise DispatchIntentInvalidInput("receipt exceeds the store size limit")
            index_digest = self._index_digest(sequence, normalized, receipt)
            connection.execute(
                "INSERT INTO dispatch_intents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sequence,
                    normalized.intent_id,
                    submission_id,
                    scope.project_id,
                    scope.task_id,
                    scope.run_id,
                    normalized.owner_identity.generation,
                    self._datetime_json(normalized.requested_at),
                    self._datetime_json(recorded_at),
                    normalized.spec_sha256,
                    normalized.history_sha256,
                    digest,
                    intent_json,
                    receipt_json,
                    index_digest,
                ),
            )
            connection.execute("UPDATE intent_head SET sequence=? WHERE singleton=1", (sequence,))
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("intent head could not be advanced")
            return stored

    def get_intent(self, intent_id: str) -> StoredFixtureDispatchIntent | None:
        identifier = self._validate_id(intent_id)
        with self._transaction() as connection:
            self._check_state(connection)
            row = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE intent_id=? LIMIT 1", (identifier,)
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def get_submission_intent(self, submission_id: str) -> StoredFixtureDispatchIntent | None:
        identifier = self._validate_id(submission_id)
        with self._transaction() as connection:
            self._check_state(connection)
            row = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE submission_id=? LIMIT 1", (identifier,)
            ).fetchone()
            return None if row is None else self._load_row(connection, self._db_int(row[0]))

    def list_intents(
        self, *, limit: int = 64, cursor: FixtureDispatchIntentCursor | None = None
    ) -> FixtureDispatchIntentPage:
        if type(limit) is not int or not 1 <= limit <= 64:
            raise DispatchIntentInvalidInput("limit must be an integer from 1 through 64")
        normalized_cursor = None
        if cursor is not None:
            if not isinstance(cursor, FixtureDispatchIntentCursor):
                raise DispatchIntentInvalidInput("cursor is invalid")
            try:
                strict_cursor = FixtureDispatchIntentCursor.model_validate(
                    cursor.model_dump(mode="python", warnings=False), strict=True
                )
                normalized_cursor = FixtureDispatchIntentCursor.model_validate_json(
                    _canonical(strict_cursor)
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise DispatchIntentInvalidInput("cursor is invalid") from error
            if normalized_cursor.runtime_id != self._runtime_id:
                raise DispatchIntentInvalidInput("cursor Runtime does not match this store")
        with self._transaction() as connection:
            head, _ = self._check_state(connection)
            through = head if normalized_cursor is None else normalized_cursor.through_sequence
            after = 0 if normalized_cursor is None else normalized_cursor.after_sequence
            if through > head:
                raise DispatchIntentInvalidInput("cursor watermark is ahead of the store")
            available = connection.execute(
                "SELECT sequence FROM dispatch_intents WHERE sequence>? AND sequence<=? "
                "ORDER BY sequence LIMIT 65",
                (after, through),
            ).fetchmany(65)
            chosen = [self._db_int(row[0]) for row in available[:limit]]
            summaries = []
            for sequence in chosen:
                stored = self._load_row(connection, sequence)
                item = stored.intent
                summaries.append(
                    FixtureDispatchIntentSummary(
                        receipt=stored.receipt,
                        owner_generation=item.owner_identity.generation,
                        requested_at=item.requested_at,
                        spec_sha256=item.spec_sha256,
                        history_sha256=item.history_sha256,
                    )
                )
            next_cursor = None
            if len(available) > len(chosen) and chosen:
                next_cursor = FixtureDispatchIntentCursor(
                    runtime_id=self._runtime_id, after_sequence=chosen[-1], through_sequence=through
                )
            return FixtureDispatchIntentPage(
                runtime_id=self._runtime_id,
                summaries=tuple(summaries),
                through_sequence=through,
                next_cursor=next_cursor,
            )

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                app, version = self._header(connection)
                objects = self._objects(connection)
                if app == _APP_ID and version == _VERSION:
                    self._check_state(connection)
                    connection.rollback()
                    return
                page_count = connection.execute("PRAGMA page_count").fetchone()[0]
                free_pages = connection.execute("PRAGMA freelist_count").fetchone()[0]
                if app != 0 or version != 0 or objects or page_count > 1 or free_pages != 0:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                connection.execute(_SCHEMA["intent_metadata"])
                connection.executemany(
                    "INSERT INTO intent_metadata(key,value) VALUES (?,?)",
                    (
                        ("format_id", _FORMAT_ID),
                        ("format_version", str(_VERSION)),
                        ("runtime_id", self._runtime_id),
                        ("mode", _MODE),
                    ),
                )
                connection.execute(_SCHEMA["intent_head"])
                connection.execute("INSERT INTO intent_head(singleton,sequence) VALUES (1,0)")
                connection.execute(_SCHEMA["dispatch_intents"])
                connection.execute(f"PRAGMA application_id={_APP_ID}")
                connection.execute(f"PRAGMA user_version={_VERSION}")
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _check_state(self, connection: sqlite3.Connection) -> tuple[int, list[dict[str, object]]]:
        app, version = self._header(connection)
        if app != _APP_ID or version != _VERSION:
            raise UnsupportedStorageFormat("database format identity or version changed")
        self._validate_schema(connection)
        metadata = self._validate_metadata(connection)
        if metadata["runtime_id"] != self._runtime_id or metadata["mode"] != _MODE:
            raise UnsupportedStorageFormat("intent store Runtime or mode is unsupported")
        heads = connection.execute(
            "SELECT typeof(singleton), CASE WHEN typeof(singleton)='integer' AND singleton=1 "
            "THEN singleton END, typeof(sequence), CASE WHEN typeof(sequence)='integer' "
            "AND sequence BETWEEN 0 AND 1024 THEN sequence END FROM intent_head LIMIT 2"
        ).fetchmany(2)
        if (
            len(heads) != 1
            or heads[0][0] != "integer"
            or heads[0][1] != 1
            or heads[0][2] != "integer"
        ):
            raise StorageCorruptionError("intent head is malformed")
        head = self._db_int(heads[0][3])
        rows = connection.execute(
            """SELECT typeof(sequence), CASE WHEN typeof(sequence)='integer' AND sequence
            BETWEEN 1 AND 1024 THEN sequence END,
            typeof(intent_id), length(CAST(intent_id AS BLOB)), typeof(submission_id),
            length(CAST(submission_id AS BLOB)),
            typeof(project_id), length(CAST(project_id AS BLOB)), typeof(task_id),
            length(CAST(task_id AS BLOB)),
            typeof(run_id), length(CAST(run_id AS BLOB)), typeof(owner_generation),
            length(CAST(owner_generation AS BLOB)),
            typeof(requested_at), length(CAST(requested_at AS BLOB)), typeof(recorded_at),
            length(CAST(recorded_at AS BLOB)),
            typeof(spec_sha256), length(CAST(spec_sha256 AS BLOB)), typeof(history_sha256),
            length(CAST(history_sha256 AS BLOB)),
            typeof(intent_sha256), length(CAST(intent_sha256 AS BLOB)), typeof(index_sha256),
            length(CAST(index_sha256 AS BLOB)),
            CASE WHEN typeof(intent_id)='text' AND length(CAST(intent_id AS BLOB)) BETWEEN 1
            AND 64 THEN intent_id END,
            CASE WHEN typeof(submission_id)='text' AND length(CAST(submission_id AS BLOB))
            BETWEEN 1 AND 64 THEN submission_id END,
            CASE WHEN typeof(project_id)='text' AND length(CAST(project_id AS BLOB)) BETWEEN 1
            AND 64 THEN project_id END,
            CASE WHEN typeof(task_id)='text' AND length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64
            THEN task_id END,
            CASE WHEN typeof(run_id)='text' AND length(CAST(run_id AS BLOB)) BETWEEN 1 AND 64
            THEN run_id END,
            CASE WHEN typeof(owner_generation)='integer' AND owner_generation BETWEEN 1 AND
            9223372036854775807 THEN owner_generation END,
            CASE WHEN typeof(requested_at)='text' AND length(CAST(requested_at AS BLOB))
            BETWEEN 1 AND 40 THEN requested_at END,
            CASE WHEN typeof(recorded_at)='text' AND length(CAST(recorded_at AS BLOB)) BETWEEN
            1 AND 40 THEN recorded_at END,
            CASE WHEN typeof(spec_sha256)='text' AND length(CAST(spec_sha256 AS BLOB))=64 THEN
            spec_sha256 END,
            CASE WHEN typeof(history_sha256)='text' AND length(CAST(history_sha256 AS BLOB))=64
            THEN history_sha256 END,
            CASE WHEN typeof(intent_sha256)='text' AND length(CAST(intent_sha256 AS BLOB))=64
            THEN intent_sha256 END,
            CASE WHEN typeof(index_sha256)='text' AND length(CAST(index_sha256 AS BLOB))=64
            THEN index_sha256 END
            FROM dispatch_intents ORDER BY sequence LIMIT 1025"""
        ).fetchmany(1025)
        if len(rows) != head or head > _MAX_SEQUENCE:
            raise StorageCorruptionError("intent head does not match retained sequence keys")
        result: list[dict[str, object]] = []
        seen_ids: set[str] = set()
        seen_submissions: set[str] = set()
        seen_scopes: set[tuple[str, str]] = set()
        for row in rows:
            if (
                row[0] != "integer"
                or row[2] != "text"
                or row[4] != "text"
                or row[6] != "text"
                or row[8] != "text"
                or row[10] != "text"
                or row[12] != "integer"
                or row[14] != "text"
                or row[16] != "text"
                or row[18] != "text"
                or row[20] != "text"
                or row[22] != "text"
                or row[24] != "text"
            ):
                raise StorageCorruptionError("intent index has invalid storage types")
            lengths = (3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 25)
            maximums = (64, 64, 64, 64, 64, 20, 40, 40, 64, 64, 64, 64)
            if any(
                type(row[i]) is not int or not 1 <= row[i] <= maxlen
                for i, maxlen in zip(lengths, maximums, strict=True)
            ):
                raise StorageCorruptionError("intent index has invalid byte lengths")
            seq = self._db_int(row[1])
            values = row[26:38]
            (
                intent_id,
                submission_id,
                project_id,
                task_id,
                run_id,
                generation,
                requested_at,
                recorded_at,
                spec_sha,
                history_sha,
                intent_sha,
                index_sha,
            ) = values
            try:
                if type(generation) is not int or not 1 <= generation <= 2**63 - 1:
                    raise ValueError("owner generation is outside its supported range")
                for identifier in (intent_id, submission_id, project_id, task_id, run_id):
                    self._validate_id(identifier)
                for digest in (spec_sha, history_sha, intent_sha, index_sha):
                    self._validate_digest(digest)
                requested_at = _timestamp(requested_at)
                recorded_at = _timestamp(recorded_at)
            except (DispatchIntentInvalidInput, TypeError, ValueError) as error:
                raise StorageCorruptionError("intent index identity is malformed") from error
            if (
                intent_id in seen_ids
                or submission_id in seen_submissions
                or (project_id, task_id) in seen_scopes
            ):
                raise StorageCorruptionError("intent index contains duplicate identity")
            seen_ids.add(intent_id)
            seen_submissions.add(submission_id)
            seen_scopes.add((project_id, task_id))
            projection = {
                "format_version": 1,
                "mode": _MODE,
                "runtime_id": self._runtime_id,
                "sequence": seq,
                "intent_id": intent_id,
                "submission_id": submission_id,
                "project_id": project_id,
                "task_id": task_id,
                "run_id": run_id,
                "owner_generation": generation,
                "requested_at": requested_at,
                "recorded_at": recorded_at,
                "spec_sha256": spec_sha,
                "history_sha256": history_sha,
                "intent_sha256": intent_sha,
            }
            expected = hashlib.sha256(
                json.dumps(
                    projection,
                    ensure_ascii=True,
                    allow_nan=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("ascii")
            ).hexdigest()
            if expected != index_sha:
                raise StorageCorruptionError("intent index checksum does not match")
            result.append(projection)
        if tuple(item["sequence"] for item in result) != tuple(range(1, head + 1)):
            raise StorageCorruptionError("intent sequence index is malformed")
        return head, result

    def _load_row(
        self, connection: sqlite3.Connection, sequence: int
    ) -> StoredFixtureDispatchIntent:
        row = connection.execute(
            """SELECT typeof(intent_id),length(CAST(intent_id AS BLOB)),
            typeof(submission_id),length(CAST(submission_id AS BLOB)),
            typeof(project_id),length(CAST(project_id AS BLOB)),
            typeof(task_id),length(CAST(task_id AS BLOB)),
            typeof(run_id),length(CAST(run_id AS BLOB)),
            typeof(owner_generation),length(CAST(owner_generation AS BLOB)),
            typeof(requested_at),length(CAST(requested_at AS BLOB)),
            typeof(recorded_at),length(CAST(recorded_at AS BLOB)),
            typeof(spec_sha256),length(CAST(spec_sha256 AS BLOB)),
            typeof(history_sha256),length(CAST(history_sha256 AS BLOB)),
            typeof(intent_sha256),length(CAST(intent_sha256 AS BLOB)),
            typeof(intent_json),length(CAST(intent_json AS BLOB)),
            typeof(receipt_json),length(CAST(receipt_json AS BLOB)),
            typeof(index_sha256),length(CAST(index_sha256 AS BLOB))
            FROM dispatch_intents WHERE sequence=? LIMIT 1""",
            (sequence,),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("intent sequence references a missing row")
        types = row[::2]
        lengths = row[1::2]
        limits = (64, 64, 64, 64, 64, None, 40, 40, 64, 64, 64, _MAX_INTENT, _MAX_RECEIPT, 64)
        if any(kind != "text" for i, kind in enumerate(types) if i != 5) or types[5] != "integer":
            raise StorageCorruptionError("intent row has invalid storage types")
        if any(
            type(size) is not int or (max_size is not None and not 1 <= size <= max_size)
            for size, max_size in zip(lengths, limits, strict=True)
        ):
            raise StorageCorruptionError("intent row has invalid sizes")
        values = connection.execute(
            """SELECT intent_id,submission_id,project_id,task_id,run_id,owner_generation,
            requested_at,recorded_at,spec_sha256,history_sha256,intent_sha256,intent_json,
            receipt_json,index_sha256 FROM dispatch_intents WHERE sequence=? LIMIT 1""",
            (sequence,),
        ).fetchone()
        try:
            intent = FixtureDispatchIntent.model_validate_json(values[11])
            receipt = FixtureDispatchIntentReceipt.model_validate_json(values[12])
            if _canonical(intent) != values[11] or _canonical(receipt) != values[12]:
                raise ValueError("payload JSON is not canonical")
            stored = StoredFixtureDispatchIntent(intent=intent, receipt=receipt)
            expected = (
                intent.intent_id,
                intent.submission_receipt.submission_id,
                intent.submission_receipt.scope.project_id,
                intent.submission_receipt.scope.task_id,
                intent.submission_receipt.scope.run_id,
                intent.owner_identity.generation,
                self._datetime_json(intent.requested_at),
                self._datetime_json(receipt.recorded_at),
                intent.spec_sha256,
                intent.history_sha256,
                intent.intent_sha256,
            )
            if (
                tuple(values[:11]) != expected
                or receipt.sequence != sequence
                or receipt.runtime_id != self._runtime_id
            ):
                raise ValueError("payload does not agree with its index")
            if hashlib.sha256(values[11].encode("ascii")).hexdigest() != intent.intent_sha256:
                raise ValueError("intent digest does not match")
            if self._index_digest(sequence, intent, receipt) != values[13]:
                raise ValueError("index digest does not match")
            return stored
        except (ValidationError, TypeError, ValueError, UnicodeError) as error:
            raise StorageCorruptionError("stored intent is malformed or inconsistent") from error

    def _validate_metadata(self, connection: sqlite3.Connection) -> dict[str, str]:
        rows = connection.execute(
            """SELECT typeof(key),length(CAST(key AS BLOB)),
            typeof(value),length(CAST(value AS BLOB)) FROM intent_metadata LIMIT 5"""
        ).fetchmany(5)
        if len(rows) != 4 or any(
            a != "text" or not 1 <= b <= 32 or c != "text" or not 1 <= d <= 64
            for a, b, c, d in rows
        ):
            raise StorageCorruptionError("intent metadata is malformed")
        keys = connection.execute(
            """SELECT CASE WHEN length(CAST(key AS BLOB))<=32 THEN key END
            FROM intent_metadata LIMIT 5"""
        ).fetchmany(5)
        names = tuple(row[0] for row in keys)
        expected = {"format_id", "format_version", "runtime_id", "mode"}
        if len(names) != 4 or set(names) != expected:
            raise StorageCorruptionError("intent metadata is malformed")
        metadata = {}
        for key in names:
            row = connection.execute(
                """SELECT CASE WHEN length(CAST(value AS BLOB))<=64 THEN value END
                FROM intent_metadata WHERE key=? LIMIT 1""",
                (key,),
            ).fetchone()
            if row is None or not isinstance(row[0], str):
                raise StorageCorruptionError("intent metadata is malformed")
            metadata[key] = row[0]
        if metadata["format_id"] != _FORMAT_ID or metadata["format_version"] != str(_VERSION):
            raise UnsupportedStorageFormat("intent metadata format is unsupported")
        try:
            self._validate_id(metadata["runtime_id"])
        except DispatchIntentInvalidInput as error:
            raise StorageCorruptionError("intent Runtime metadata is malformed") from error
        if metadata["mode"] != _MODE:
            raise UnsupportedStorageFormat("intent store mode is unsupported")
        return metadata

    def _validate_schema(self, connection: sqlite3.Connection) -> None:
        if self._objects(connection) != {("table", name) for name in _TABLES}:
            raise UnsupportedStorageFormat("intent database schema has unexpected objects")
        for table, expected in _COLUMNS.items():
            ddl_size = connection.execute(
                """SELECT typeof(sql),length(CAST(sql AS BLOB))
                FROM sqlite_master WHERE type='table' AND name=? LIMIT 1""",
                (table,),
            ).fetchone()
            if ddl_size is None or ddl_size[0] != "text" or ddl_size[1] > 4096:
                raise UnsupportedStorageFormat("intent table constraints are unsupported")
            ddl = connection.execute(
                """SELECT CASE WHEN length(CAST(sql AS BLOB))<=4096 THEN sql END
                FROM sqlite_master WHERE type='table' AND name=? LIMIT 1""",
                (table,),
            ).fetchone()
            if (
                ddl is None
                or ddl[0] is None
                or " ".join(ddl[0].split()).upper() != " ".join(_SCHEMA[table].split()).upper()
            ):
                raise UnsupportedStorageFormat("intent table constraints are unsupported")
            actual = tuple(
                row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchmany(20)
            )
            if actual != expected:
                raise UnsupportedStorageFormat("intent table columns are unsupported")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = None
        try:
            connection = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
            raise StorageCorruptionError("intent database operation failed") from error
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
            """SELECT CASE WHEN length(CAST(type AS BLOB))<=16 THEN type END,
            CASE WHEN length(CAST(name AS BLOB))<=64 THEN name END
            FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' LIMIT 4"""
        ).fetchmany(5)
        if any(row[0] is None or row[1] is None for row in rows):
            raise UnsupportedStorageFormat("database has an oversized schema object")
        return {(row[0], row[1]) for row in rows}

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int:
            raise StorageCorruptionError("intent index contains a non-integer")
        return value

    @staticmethod
    def _validate_id(value: object) -> str:
        try:
            return _ID.validate_python(value, strict=True)
        except (ValidationError, TypeError) as error:
            raise DispatchIntentInvalidInput("identifier is invalid") from error

    @staticmethod
    def _validate_digest(value: object) -> str:
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise DispatchIntentInvalidInput("digest is invalid")
        return value

    @staticmethod
    def _validate_intent(value: FixtureDispatchIntent) -> FixtureDispatchIntent:
        try:
            if not isinstance(value, FixtureDispatchIntent):
                raise TypeError("intent must be a FixtureDispatchIntent")
            strict_value = FixtureDispatchIntent.model_validate(
                value.model_dump(mode="python", warnings=False), strict=True
            )
            return FixtureDispatchIntent.model_validate_json(_canonical(strict_value))
        except (ValidationError, TypeError, ValueError) as error:
            raise DispatchIntentInvalidInput("dispatch intent is invalid") from error

    @staticmethod
    def _datetime_json(value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")

    @classmethod
    def _index_digest(
        cls, sequence: int, intent: FixtureDispatchIntent, receipt: FixtureDispatchIntentReceipt
    ) -> str:
        scope = intent.submission_receipt.scope
        projection = {
            "format_version": 1,
            "mode": _MODE,
            "runtime_id": receipt.runtime_id,
            "sequence": sequence,
            "intent_id": intent.intent_id,
            "submission_id": receipt.submission_id,
            "project_id": scope.project_id,
            "task_id": scope.task_id,
            "run_id": scope.run_id,
            "owner_generation": intent.owner_identity.generation,
            "requested_at": cls._datetime_json(intent.requested_at),
            "recorded_at": cls._datetime_json(receipt.recorded_at),
            "spec_sha256": intent.spec_sha256,
            "history_sha256": intent.history_sha256,
            "intent_sha256": receipt.intent_sha256,
        }
        return hashlib.sha256(
            json.dumps(
                projection,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
        ).hexdigest()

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
            raise StorageUnavailable("intent database is busy or unavailable") from error
        raise StorageCorruptionError("intent database operation failed") from error


__all__ = ["SQLiteFixtureDispatchIntentStore"]
