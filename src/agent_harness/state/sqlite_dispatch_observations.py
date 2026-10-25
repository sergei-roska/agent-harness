"""Standalone SQLite retention for caller-reported fixture observations."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.state.dispatch_observations import (
    DispatchObservationConflict,
    DispatchObservationInvalidInput,
    DispatchObservationStoreFull,
    FixtureDispatchObservation,
    FixtureDispatchObservationCursor,
    FixtureDispatchObservationPage,
    FixtureDispatchObservationReceipt,
    FixtureDispatchObservationSummary,
    FixtureRunnerObservationClaim,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-fixture-dispatch-observations"
_APP_ID = 1096111182
_VERSION = 1
_MODE = "FIXTURE_DISPATCH"
_MAX_SEQUENCE = 1024
_MAX_PER_INTENT = 64
_MAX_OBSERVATION = 131_072
_MAX_ORIGINAL = 81_920
_MAX_RECEIPT = 8192
_ID = TypeAdapter(OpaqueId)
_TABLES = {"observation_metadata", "observation_head", "dispatch_observations"}
_SCHEMA = {
    "observation_metadata": (
        "CREATE TABLE observation_metadata (key TEXT PRIMARY KEY CHECK(typeof(key)='text' "
        "AND length(CAST(key AS BLOB)) BETWEEN 1 AND 32), value TEXT NOT NULL "
        "CHECK(typeof(value)='text' AND length(CAST(value AS BLOB)) BETWEEN 1 AND 64))"
    ),
    "observation_head": (
        "CREATE TABLE observation_head ("
        "singleton INTEGER PRIMARY KEY CHECK(typeof(singleton)='integer' AND singleton=1), "
        "sequence INTEGER NOT NULL CHECK(typeof(sequence)='integer' AND "
        "sequence BETWEEN 0 AND 1024))"
    ),
    "dispatch_observations": (
        "CREATE TABLE dispatch_observations ("
        "sequence INTEGER PRIMARY KEY CHECK(typeof(sequence)='integer' AND "
        "sequence BETWEEN 1 AND 1024), "
        "observation_id TEXT NOT NULL UNIQUE CHECK(typeof(observation_id)='text' AND "
        "length(CAST(observation_id AS BLOB)) BETWEEN 1 AND 64), "
        "intent_id TEXT NOT NULL CHECK(typeof(intent_id)='text' AND "
        "length(CAST(intent_id AS BLOB)) BETWEEN 1 AND 64), "
        "submission_id TEXT NOT NULL CHECK(typeof(submission_id)='text' AND "
        "length(CAST(submission_id AS BLOB)) BETWEEN 1 AND 64), "
        "project_id TEXT NOT NULL CHECK(typeof(project_id)='text' AND "
        "length(CAST(project_id AS BLOB)) BETWEEN 1 AND 64), "
        "task_id TEXT NOT NULL CHECK(typeof(task_id)='text' AND "
        "length(CAST(task_id AS BLOB)) BETWEEN 1 AND 64), "
        "run_id TEXT NOT NULL CHECK(typeof(run_id)='text' AND "
        "length(CAST(run_id AS BLOB)) BETWEEN 1 AND 64), "
        "intent_sha256 TEXT NOT NULL CHECK(typeof(intent_sha256)='text' AND "
        "length(CAST(intent_sha256 AS BLOB))=64), "
        "intent_sequence INTEGER NOT NULL CHECK(typeof(intent_sequence)='integer' AND "
        "intent_sequence BETWEEN 1 AND 1024), "
        "intent_recorded_at TEXT NOT NULL CHECK(typeof(intent_recorded_at)='text' AND "
        "length(CAST(intent_recorded_at AS BLOB)) BETWEEN 1 AND 40), "
        "original_sha256 TEXT NOT NULL CHECK(typeof(original_sha256)='text' AND "
        "length(CAST(original_sha256 AS BLOB))=64), "
        "observer_generation INTEGER NOT NULL CHECK(typeof(observer_generation)='integer' AND "
        "observer_generation BETWEEN 1 AND 9223372036854775807), "
        "observed_at TEXT NOT NULL CHECK(typeof(observed_at)='text' AND "
        "length(CAST(observed_at AS BLOB)) BETWEEN 1 AND 40), "
        "spec_digest TEXT NOT NULL CHECK(typeof(spec_digest)='text' AND "
        "length(CAST(spec_digest AS BLOB))=64), "
        "status TEXT NOT NULL CHECK(typeof(status)='text' AND status IN "
        "('CLOSED','WAITING_RECONCILIATION','CANCELLED_BEFORE_DISPATCH','BUSY')), "
        "task_state TEXT CHECK(task_state IS NULL OR (typeof(task_state)='text' AND task_state IN "
        "('COMPLETED','FAILED','CANCELLED'))), "
        "task_storage_revision INTEGER CHECK(task_storage_revision IS NULL OR "
        "(typeof(task_storage_revision)='integer' AND "
        "task_storage_revision BETWEEN 1 AND 9223372036854775807)), "
        "run_storage_revision INTEGER CHECK(run_storage_revision IS NULL OR "
        "(typeof(run_storage_revision)='integer' AND "
        "run_storage_revision BETWEEN 1 AND 9223372036854775807)), "
        "observation_sha256 TEXT NOT NULL CHECK(typeof(observation_sha256)='text' AND "
        "length(CAST(observation_sha256 AS BLOB))=64), "
        "recorded_at TEXT NOT NULL CHECK(typeof(recorded_at)='text' AND "
        "length(CAST(recorded_at AS BLOB)) BETWEEN 1 AND 40), "
        "observation_json TEXT NOT NULL CHECK(typeof(observation_json)='text' AND "
        "length(CAST(observation_json AS BLOB)) BETWEEN 1 AND 131072), "
        "receipt_json TEXT NOT NULL CHECK(typeof(receipt_json)='text' AND "
        "length(CAST(receipt_json AS BLOB)) BETWEEN 1 AND 8192), "
        "index_sha256 TEXT NOT NULL CHECK(typeof(index_sha256)='text' AND "
        "length(CAST(index_sha256 AS BLOB))=64))"
    ),
}
_COLUMNS = {
    "observation_metadata": ("key", "value"),
    "observation_head": ("singleton", "sequence"),
    "dispatch_observations": (
        "sequence",
        "observation_id",
        "intent_id",
        "submission_id",
        "project_id",
        "task_id",
        "run_id",
        "intent_sha256",
        "intent_sequence",
        "intent_recorded_at",
        "original_sha256",
        "observer_generation",
        "observed_at",
        "spec_digest",
        "status",
        "task_state",
        "task_storage_revision",
        "run_storage_revision",
        "observation_sha256",
        "recorded_at",
        "observation_json",
        "receipt_json",
        "index_sha256",
    ),
}
_INDEX_STRING_LIMITS = {
    "observation_id": 64,
    "intent_id": 64,
    "submission_id": 64,
    "project_id": 64,
    "task_id": 64,
    "run_id": 64,
    "intent_sha256": 64,
    "intent_recorded_at": 40,
    "original_sha256": 64,
    "observed_at": 40,
    "spec_digest": 64,
    "status": 32,
    "task_state": 16,
    "observation_sha256": 64,
    "recorded_at": 40,
    "index_sha256": 64,
}
_INDEX_INTEGER_LIMITS = {
    "intent_sequence": (1, _MAX_SEQUENCE),
    "observer_generation": (1, 2**63 - 1),
    "task_storage_revision": (1, 2**63 - 1),
    "run_storage_revision": (1, 2**63 - 1),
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


def _index_query() -> str:
    select = [
        "typeof(sequence) AS sequence_type",
        "CASE WHEN typeof(sequence)='integer' AND sequence BETWEEN 1 AND 1024 "
        "THEN sequence END AS sequence_value",
    ]
    for name, maximum in _INDEX_STRING_LIMITS.items():
        nullable = name == "task_state"
        condition = (
            f"typeof({name})='text' AND length(CAST({name} AS BLOB)) BETWEEN 1 AND {maximum}"
        )
        guard = f"({name} IS NULL OR {condition})" if nullable else condition
        select.extend(
            (
                f"typeof({name}) AS {name}_type",
                f"length(CAST({name} AS BLOB)) AS {name}_bytes",
                f"CASE WHEN {guard} THEN {name} END AS {name}_value",
            )
        )
    for name, (minimum, maximum) in _INDEX_INTEGER_LIMITS.items():
        nullable = name in {"task_storage_revision", "run_storage_revision"}
        condition = f"typeof({name})='integer' AND {name} BETWEEN {minimum} AND {maximum}"
        guard = f"({name} IS NULL OR {condition})" if nullable else condition
        select.extend(
            (
                f"typeof({name}) AS {name}_type",
                f"CASE WHEN {guard} THEN {name} END AS {name}_value",
            )
        )
    return f"SELECT {', '.join(select)} FROM dispatch_observations ORDER BY sequence LIMIT 1025"


class SQLiteFixtureDispatchObservationStore:
    """Persist caller-reported returns without granting retry or settlement authority."""

    def __init__(
        self,
        path: Path,
        runtime_id: str,
        *,
        timeout: float = 0.05,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if not isinstance(path, Path):
            raise DispatchObservationInvalidInput("path must be an explicit Path")
        self._runtime_id = self._validate_id(runtime_id)
        if type(timeout) not in (int, float) or not 0 < timeout <= 30:
            raise DispatchObservationInvalidInput("timeout is outside the supported range")
        if not math.isfinite(timeout):
            raise DispatchObservationInvalidInput("timeout is outside the supported range")
        if not callable(clock):
            raise DispatchObservationInvalidInput("clock must be callable")
        self._path = path
        self._timeout = float(timeout)
        self._clock = clock
        try:
            parent_is_directory = path.parent.is_dir()
        except OSError as error:
            raise StorageUnavailable("observation database parent is unavailable") from error
        if not parent_is_directory:
            raise DispatchObservationInvalidInput("database parent directory must already exist")
        self._initialize()

    def register(self, observation: FixtureDispatchObservation) -> StoredFixtureDispatchObservation:
        normalized = self._validate_observation(observation)
        if normalized.original.receipt.runtime_id != self._runtime_id:
            raise DispatchObservationConflict("observation Runtime does not match this store")
        observation_json = _canonical(normalized)
        original_json = _canonical(normalized.original)
        if len(observation_json.encode("ascii")) > _MAX_OBSERVATION:
            raise DispatchObservationInvalidInput("observation exceeds the store size limit")
        if len(original_json.encode("ascii")) > _MAX_ORIGINAL:
            raise DispatchObservationInvalidInput("original intent exceeds the store size limit")
        with self._transaction(write=True) as connection:
            head, rows = self._check_state(connection)
            existing = next(
                (row for row in rows if row["observation_id"] == normalized.observation_id), None
            )
            if existing is not None:
                stored = self._load_row(connection, self._db_int(existing["sequence"]))
                if _canonical(stored.observation) == observation_json:
                    return stored
                raise DispatchObservationConflict(
                    "observation identity already contains different data"
                )

            original = normalized.original
            original_receipt = original.receipt
            scope = original_receipt.scope
            intent_id = original.intent.intent_id
            context_rows = [row for row in rows if row["intent_id"] == intent_id]
            project_rows = [
                row
                for row in rows
                if row["project_id"] == scope.project_id and row["task_id"] == scope.task_id
            ]
            submission_rows = [
                row for row in rows if row["submission_id"] == original_receipt.submission_id
            ]
            for row in (*project_rows, *submission_rows):
                if row["intent_id"] != intent_id:
                    raise DispatchObservationConflict(
                        "Project/Task or submission is bound to another intent"
                    )
            if context_rows:
                previous = self._load_row(connection, self._db_int(context_rows[0]["sequence"]))
                if _canonical(previous.observation.original) != original_json:
                    raise DispatchObservationConflict(
                        "intent is already bound to a different original receipt or claim"
                    )
                if any(
                    row["project_id"] != scope.project_id
                    or row["task_id"] != scope.task_id
                    or row["run_id"] != scope.run_id
                    or row["submission_id"] != original_receipt.submission_id
                    or row["intent_sha256"] != original_receipt.intent_sha256
                    or row["intent_sequence"] != original_receipt.sequence
                    or row["intent_recorded_at"]
                    != self._datetime_json(original_receipt.recorded_at)
                    or row["original_sha256"] != normalized.original_sha256
                    or row["spec_digest"] != normalized.runner_observation.spec_digest
                    for row in context_rows
                ):
                    raise StorageCorruptionError("observation intent context is inconsistent")
            if head >= _MAX_SEQUENCE:
                raise DispatchObservationStoreFull("observation store has reached capacity")
            if len(context_rows) >= _MAX_PER_INTENT:
                raise DispatchObservationStoreFull("intent observation capacity has been reached")

            try:
                observed = self._clock()
                if (
                    not isinstance(observed, datetime)
                    or observed.tzinfo is None
                    or observed.utcoffset() is None
                ):
                    raise ValueError("clock must return an aware datetime")
                recorded_at = observed.astimezone(UTC)
                if rows and recorded_at < datetime.fromisoformat(
                    str(rows[-1]["recorded_at"]).replace("Z", "+00:00")
                ):
                    raise ValueError("clock moved backwards")
            except Exception as error:
                raise StorageUnavailable(
                    "observation store clock is invalid or unavailable"
                ) from error

            sequence = head + 1
            receipt = FixtureDispatchObservationReceipt(
                runtime_id=self._runtime_id,
                observation_id=normalized.observation_id,
                intent_receipt=original_receipt,
                observation_sha256=normalized.observation_sha256,
                sequence=sequence,
                recorded_at=recorded_at,
            )
            stored = StoredFixtureDispatchObservation(observation=normalized, receipt=receipt)
            receipt_json = _canonical(receipt)
            if len(receipt_json.encode("ascii")) > _MAX_RECEIPT:
                raise DispatchObservationInvalidInput("receipt exceeds the store size limit")
            projection = self._index_projection(sequence, normalized, receipt)
            index_sha256 = self._index_digest(projection)
            connection.execute(
                "INSERT INTO dispatch_observations VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sequence,
                    normalized.observation_id,
                    intent_id,
                    original_receipt.submission_id,
                    scope.project_id,
                    scope.task_id,
                    scope.run_id,
                    original_receipt.intent_sha256,
                    original_receipt.sequence,
                    self._datetime_json(original_receipt.recorded_at),
                    normalized.original_sha256,
                    normalized.observer_identity.generation,
                    self._datetime_json(normalized.observed_at),
                    normalized.runner_observation.spec_digest,
                    normalized.runner_observation.status,
                    normalized.runner_observation.task_state,
                    normalized.runner_observation.task_storage_revision,
                    normalized.runner_observation.run_storage_revision,
                    normalized.observation_sha256,
                    self._datetime_json(recorded_at),
                    observation_json,
                    receipt_json,
                    index_sha256,
                ),
            )
            connection.execute(
                "UPDATE observation_head SET sequence=? WHERE singleton=1", (sequence,)
            )
            if connection.execute("SELECT changes()").fetchone()[0] != 1:
                raise StorageCorruptionError("observation head could not be advanced")
            return stored

    def get_observation(self, observation_id: str) -> StoredFixtureDispatchObservation | None:
        identifier = self._validate_id(observation_id)
        with self._transaction() as connection:
            _, rows = self._check_state(connection)
            row = next((item for item in rows if item["observation_id"] == identifier), None)
            return (
                None if row is None else self._load_row(connection, self._db_int(row["sequence"]))
            )

    def list_observations(
        self,
        *,
        intent_id: str | None = None,
        limit: int = 64,
        cursor: FixtureDispatchObservationCursor | None = None,
    ) -> FixtureDispatchObservationPage:
        normalized_intent = None if intent_id is None else self._validate_id(intent_id)
        if type(limit) is not int or not 1 <= limit <= 64:
            raise DispatchObservationInvalidInput("limit must be an integer from 1 through 64")
        normalized_cursor = None
        if cursor is not None:
            if not isinstance(cursor, FixtureDispatchObservationCursor):
                raise DispatchObservationInvalidInput("cursor is invalid")
            try:
                strict_cursor = FixtureDispatchObservationCursor.model_validate(
                    cursor.model_dump(mode="python", warnings=False), strict=True
                )
                normalized_cursor = FixtureDispatchObservationCursor.model_validate_json(
                    _canonical(strict_cursor)
                )
            except (ValidationError, TypeError, ValueError) as error:
                raise DispatchObservationInvalidInput("cursor is invalid") from error
            if normalized_cursor.runtime_id != self._runtime_id:
                raise DispatchObservationInvalidInput("cursor Runtime does not match this store")
            if normalized_cursor.intent_id != normalized_intent:
                raise DispatchObservationInvalidInput(
                    "cursor intent filter must be repeated exactly"
                )
        with self._transaction() as connection:
            head, rows = self._check_state(connection)
            through = head if normalized_cursor is None else normalized_cursor.through_sequence
            after = 0 if normalized_cursor is None else normalized_cursor.after_sequence
            if through > head:
                raise DispatchObservationInvalidInput("cursor watermark is ahead of the store")
            available = [
                row
                for row in rows
                if after < self._db_int(row["sequence"]) <= through
                and (normalized_intent is None or row["intent_id"] == normalized_intent)
            ]
            chosen = available[:limit]
            summaries: list[FixtureDispatchObservationSummary] = []
            for row in chosen:
                stored = self._load_row(connection, self._db_int(row["sequence"]))
                summaries.append(
                    FixtureDispatchObservationSummary(
                        receipt=stored.receipt,
                        observer_generation=stored.observation.observer_identity.generation,
                        observed_at=stored.observation.observed_at,
                        runner_observation=stored.observation.runner_observation,
                    )
                )
            next_cursor = None
            if len(available) > len(chosen) and chosen:
                next_cursor = FixtureDispatchObservationCursor(
                    runtime_id=self._runtime_id,
                    intent_id=normalized_intent,
                    after_sequence=self._db_int(chosen[-1]["sequence"]),
                    through_sequence=through,
                )
            return FixtureDispatchObservationPage(
                runtime_id=self._runtime_id,
                intent_id=normalized_intent,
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
                connection.execute(_SCHEMA["observation_metadata"])
                connection.executemany(
                    "INSERT INTO observation_metadata(key,value) VALUES (?,?)",
                    (
                        ("format_id", _FORMAT_ID),
                        ("format_version", str(_VERSION)),
                        ("runtime_id", self._runtime_id),
                        ("mode", _MODE),
                    ),
                )
                connection.execute(_SCHEMA["observation_head"])
                connection.execute("INSERT INTO observation_head(singleton,sequence) VALUES (1,0)")
                connection.execute(_SCHEMA["dispatch_observations"])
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
            raise UnsupportedStorageFormat("observation database identity or version changed")
        self._validate_schema(connection)
        metadata = self._validate_metadata(connection)
        if metadata["runtime_id"] != self._runtime_id or metadata["mode"] != _MODE:
            raise UnsupportedStorageFormat("observation Runtime or mode is unsupported")
        heads = connection.execute(
            "SELECT typeof(singleton), CASE WHEN typeof(singleton)='integer' AND singleton=1 "
            "THEN singleton END, typeof(sequence), CASE WHEN typeof(sequence)='integer' "
            "AND sequence BETWEEN 0 AND 1024 THEN sequence END FROM observation_head LIMIT 2"
        ).fetchmany(2)
        if (
            len(heads) != 1
            or heads[0][0] != "integer"
            or heads[0][1] != 1
            or heads[0][2] != "integer"
        ):
            raise StorageCorruptionError("observation head is malformed")
        head = self._db_int(heads[0][3])
        rows = connection.execute(_index_query()).fetchmany(1025)
        if head > _MAX_SEQUENCE or len(rows) != head:
            raise StorageCorruptionError("observation head does not match retained sequence keys")
        result: list[dict[str, object]] = []
        seen_ids: set[str] = set()
        intent_counts: dict[str, int] = {}
        intent_contexts: dict[str, tuple[object, ...]] = {}
        project_contexts: dict[tuple[str, str], str] = {}
        submission_contexts: dict[str, str] = {}
        last_recorded: datetime | None = None
        for row in rows:
            item = self._decode_index_row(row)
            if item["observation_id"] in seen_ids:
                raise StorageCorruptionError("observation index contains duplicate IDs")
            seen_ids.add(str(item["observation_id"]))
            sequence = self._db_int(item["sequence"])
            if sequence != len(result) + 1:
                raise StorageCorruptionError("observation sequence index is malformed")
            context = (
                item["submission_id"],
                item["project_id"],
                item["task_id"],
                item["run_id"],
                item["intent_sha256"],
                item["intent_sequence"],
                item["intent_recorded_at"],
                item["original_sha256"],
                item["spec_digest"],
            )
            intent_key = str(item["intent_id"])
            intent_counts[intent_key] = intent_counts.get(intent_key, 0) + 1
            if intent_counts[intent_key] > _MAX_PER_INTENT:
                raise StorageCorruptionError("intent observation capacity is exceeded")
            previous_context = intent_contexts.setdefault(intent_key, context)
            if previous_context != context:
                raise StorageCorruptionError("intent observation context changed")
            scope_key = (str(item["project_id"]), str(item["task_id"]))
            existing_intent = project_contexts.setdefault(scope_key, intent_key)
            if existing_intent != intent_key:
                raise StorageCorruptionError("Project/Task maps to multiple intent IDs")
            existing_intent = submission_contexts.setdefault(str(item["submission_id"]), intent_key)
            if existing_intent != intent_key:
                raise StorageCorruptionError("submission maps to multiple intent IDs")
            recorded = datetime.fromisoformat(str(item["recorded_at"]).replace("Z", "+00:00"))
            if last_recorded is not None and recorded < last_recorded:
                raise StorageCorruptionError("observation recorded_at moved backward")
            last_recorded = recorded
            expected = self._index_digest(
                {
                    "format_version": _VERSION,
                    "mode": _MODE,
                    "runtime_id": self._runtime_id,
                    **{key: value for key, value in item.items() if key != "index_sha256"},
                }
            )
            if expected != item["index_sha256"]:
                raise StorageCorruptionError("observation index checksum does not match")
            result.append(item)
        return head, result

    def _decode_index_row(self, row: sqlite3.Row) -> dict[str, object]:
        sequence_type = row["sequence_type"]
        sequence = row["sequence_value"]
        if sequence_type != "integer" or type(sequence) is not int:
            raise StorageCorruptionError("observation sequence index is malformed")
        item: dict[str, object] = {"sequence": sequence}
        for name, maximum in _INDEX_STRING_LIMITS.items():
            kind, size, value = row[f"{name}_type"], row[f"{name}_bytes"], row[f"{name}_value"]
            nullable = name == "task_state"
            if nullable and kind == "null":
                if size is not None or value is not None:
                    raise StorageCorruptionError("observation nullable index field is malformed")
            elif (
                kind != "text"
                or type(size) is not int
                or not 1 <= size <= maximum
                or not isinstance(value, str)
            ):
                raise StorageCorruptionError("observation index text field is malformed")
            item[name] = value
        for name, (minimum, maximum) in _INDEX_INTEGER_LIMITS.items():
            kind, value = row[f"{name}_type"], row[f"{name}_value"]
            nullable = name in {"task_storage_revision", "run_storage_revision"}
            if nullable and kind == "null":
                if value is not None:
                    raise StorageCorruptionError("observation nullable revision is malformed")
            elif kind != "integer" or type(value) is not int or not minimum <= value <= maximum:
                raise StorageCorruptionError("observation index revision is malformed")
            item[name] = value
        try:
            for name in (
                "observation_id",
                "intent_id",
                "submission_id",
                "project_id",
                "task_id",
                "run_id",
            ):
                self._validate_id(item[name])
            for name in (
                "intent_sha256",
                "original_sha256",
                "spec_digest",
                "observation_sha256",
                "index_sha256",
            ):
                self._validate_digest(item[name])
            for name in ("intent_recorded_at", "observed_at", "recorded_at"):
                item[name] = _timestamp(item[name])
            runner = FixtureRunnerObservationClaim(
                spec_digest=cast(str, item["spec_digest"]),
                status=cast(
                    Literal[
                        "CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"
                    ],
                    item["status"],
                ),
                task_state=cast(
                    Literal["COMPLETED", "FAILED", "CANCELLED"] | None, item["task_state"]
                ),
                task_storage_revision=cast(int | None, item["task_storage_revision"]),
                run_storage_revision=cast(int | None, item["run_storage_revision"]),
            )
            if runner.status != item["status"]:
                raise ValueError("runner return is invalid")
        except (ValidationError, DispatchObservationInvalidInput, TypeError, ValueError) as error:
            raise StorageCorruptionError("observation index value is malformed") from error
        return item

    def _load_row(
        self, connection: sqlite3.Connection, sequence: int
    ) -> StoredFixtureDispatchObservation:
        row = connection.execute(
            """SELECT typeof(observation_json),length(CAST(observation_json AS BLOB)),
            typeof(receipt_json),length(CAST(receipt_json AS BLOB))
            FROM dispatch_observations WHERE sequence=? LIMIT 1""",
            (sequence,),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("observation sequence references a missing row")
        if (
            row[0] != "text"
            or type(row[1]) is not int
            or not 1 <= row[1] <= _MAX_OBSERVATION
            or row[2] != "text"
            or type(row[3]) is not int
            or not 1 <= row[3] <= _MAX_RECEIPT
        ):
            raise StorageCorruptionError("selected observation payload size is invalid")
        values = connection.execute(
            "SELECT observation_json,receipt_json FROM dispatch_observations "
            "WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        try:
            observation = FixtureDispatchObservation.model_validate_json(values[0])
            receipt = FixtureDispatchObservationReceipt.model_validate_json(values[1])
            if _canonical(observation) != values[0] or _canonical(receipt) != values[1]:
                raise ValueError("observation payload is not canonical")
            if receipt.sequence != sequence:
                raise ValueError("receipt sequence does not match the retained row")
            stored = StoredFixtureDispatchObservation(observation=observation, receipt=receipt)
            original_json = _canonical(observation.original)
            if len(original_json.encode("ascii")) > _MAX_ORIGINAL:
                raise ValueError("embedded original exceeds its size limit")
            projection = self._index_projection(sequence, observation, receipt)
            if self._index_digest(projection) != self._stored_index_digest(connection, sequence):
                raise ValueError("observation index digest does not match selected row")
            if (
                hashlib.sha256(values[0].encode("ascii")).hexdigest()
                != observation.observation_sha256
            ):
                raise ValueError("observation digest does not match")
            if (
                hashlib.sha256(original_json.encode("ascii")).hexdigest()
                != observation.original_sha256
            ):
                raise ValueError("original digest does not match")
            self._check_selected_projection(connection, sequence, projection)
            return stored
        except (ValidationError, TypeError, ValueError, UnicodeError) as error:
            raise StorageCorruptionError(
                "stored observation is malformed or inconsistent"
            ) from error

    def _check_selected_projection(
        self, connection: sqlite3.Connection, sequence: int, projection: dict[str, object]
    ) -> None:
        selected = connection.execute(
            """SELECT observation_id,intent_id,submission_id,project_id,task_id,run_id,
            intent_sha256,intent_sequence,intent_recorded_at,original_sha256,observer_generation,
            observed_at,spec_digest,status,task_state,task_storage_revision,run_storage_revision,
            observation_sha256,recorded_at FROM dispatch_observations WHERE sequence=? LIMIT 1""",
            (sequence,),
        ).fetchone()
        if selected is None:
            raise StorageCorruptionError("selected observation row is missing")
        fields = (
            "observation_id",
            "intent_id",
            "submission_id",
            "project_id",
            "task_id",
            "run_id",
            "intent_sha256",
            "intent_sequence",
            "intent_recorded_at",
            "original_sha256",
            "observer_generation",
            "observed_at",
            "spec_digest",
            "status",
            "task_state",
            "task_storage_revision",
            "run_storage_revision",
            "observation_sha256",
            "recorded_at",
        )
        if any(selected[name] != projection[name] for name in fields):
            raise StorageCorruptionError("selected observation does not match its index")

    def _stored_index_digest(self, connection: sqlite3.Connection, sequence: int) -> str:
        row = connection.execute(
            "SELECT CASE WHEN length(CAST(index_sha256 AS BLOB))=64 THEN index_sha256 END "
            "FROM dispatch_observations WHERE sequence=? LIMIT 1",
            (sequence,),
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            raise StorageCorruptionError("selected observation index digest is malformed")
        return row[0]

    def _index_projection(
        self,
        sequence: int,
        observation: FixtureDispatchObservation,
        receipt: FixtureDispatchObservationReceipt,
    ) -> dict[str, object]:
        original = observation.original
        original_receipt = original.receipt
        scope = original_receipt.scope
        runner = observation.runner_observation
        return {
            "format_version": _VERSION,
            "mode": _MODE,
            "runtime_id": self._runtime_id,
            "sequence": sequence,
            "observation_id": observation.observation_id,
            "intent_id": original.intent.intent_id,
            "submission_id": original_receipt.submission_id,
            "project_id": scope.project_id,
            "task_id": scope.task_id,
            "run_id": scope.run_id,
            "intent_sha256": original_receipt.intent_sha256,
            "intent_sequence": original_receipt.sequence,
            "intent_recorded_at": self._datetime_json(original_receipt.recorded_at),
            "original_sha256": observation.original_sha256,
            "observer_generation": observation.observer_identity.generation,
            "observed_at": self._datetime_json(observation.observed_at),
            "spec_digest": runner.spec_digest,
            "status": runner.status,
            "task_state": runner.task_state,
            "task_storage_revision": runner.task_storage_revision,
            "run_storage_revision": runner.run_storage_revision,
            "observation_sha256": observation.observation_sha256,
            "recorded_at": self._datetime_json(receipt.recorded_at),
        }

    @staticmethod
    def _index_digest(projection: dict[str, object]) -> str:
        return hashlib.sha256(
            json.dumps(
                projection,
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
        ).hexdigest()

    def _validate_metadata(self, connection: sqlite3.Connection) -> dict[str, str]:
        rows = connection.execute(
            """SELECT typeof(key),length(CAST(key AS BLOB)),typeof(value),
            length(CAST(value AS BLOB)) FROM observation_metadata LIMIT 5"""
        ).fetchmany(5)
        if len(rows) != 4 or any(
            key_type != "text"
            or not 1 <= key_size <= 32
            or value_type != "text"
            or not 1 <= value_size <= 64
            for key_type, key_size, value_type, value_size in rows
        ):
            raise StorageCorruptionError("observation metadata is malformed")
        keys = connection.execute(
            """SELECT CASE WHEN length(CAST(key AS BLOB))<=32 THEN key END
            FROM observation_metadata LIMIT 5"""
        ).fetchmany(5)
        names = tuple(row[0] for row in keys)
        expected = {"format_id", "format_version", "runtime_id", "mode"}
        if len(names) != 4 or set(names) != expected:
            raise StorageCorruptionError("observation metadata is malformed")
        metadata: dict[str, str] = {}
        for key in names:
            row = connection.execute(
                """SELECT CASE WHEN length(CAST(value AS BLOB))<=64 THEN value END
                FROM observation_metadata WHERE key=? LIMIT 1""",
                (key,),
            ).fetchone()
            if row is None or not isinstance(row[0], str):
                raise StorageCorruptionError("observation metadata is malformed")
            metadata[key] = row[0]
        if metadata["format_id"] != _FORMAT_ID or metadata["format_version"] != str(_VERSION):
            raise UnsupportedStorageFormat("observation metadata format is unsupported")
        try:
            self._validate_id(metadata["runtime_id"])
        except DispatchObservationInvalidInput as error:
            raise StorageCorruptionError("observation Runtime metadata is malformed") from error
        if metadata["mode"] != _MODE:
            raise UnsupportedStorageFormat("observation store mode is unsupported")
        return metadata

    def _validate_schema(self, connection: sqlite3.Connection) -> None:
        if self._objects(connection) != {("table", name) for name in _TABLES}:
            raise UnsupportedStorageFormat("observation database schema has unexpected objects")
        for table, expected in _COLUMNS.items():
            ddl_size = connection.execute(
                """SELECT typeof(sql),length(CAST(sql AS BLOB)) FROM sqlite_master
                WHERE type='table' AND name=? LIMIT 1""",
                (table,),
            ).fetchone()
            if ddl_size is None or ddl_size[0] != "text" or ddl_size[1] > 8192:
                raise UnsupportedStorageFormat("observation table constraints are unsupported")
            ddl = connection.execute(
                """SELECT CASE WHEN length(CAST(sql AS BLOB))<=8192 THEN sql END
                FROM sqlite_master WHERE type='table' AND name=? LIMIT 1""",
                (table,),
            ).fetchone()
            if (
                ddl is None
                or ddl[0] is None
                or " ".join(ddl[0].split()) != " ".join(_SCHEMA[table].split())
            ):
                raise UnsupportedStorageFormat("observation table constraints are unsupported")
            columns = tuple(
                row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchmany(30)
            )
            if columns != expected:
                raise UnsupportedStorageFormat("observation table columns are unsupported")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = None
        try:
            connection = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if "not a database" in str(error).lower():
                raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
            raise StorageCorruptionError("observation database operation failed") from error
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

    @contextmanager
    def _connection_for_select(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            yield connection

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
        ).fetchmany(4)
        if any(row[0] is None or row[1] is None for row in rows):
            raise UnsupportedStorageFormat("observation database has an oversized schema object")
        return {(row[0], row[1]) for row in rows}

    @staticmethod
    def _db_int(value: object) -> int:
        if type(value) is not int:
            raise StorageCorruptionError("observation index contains a non-integer")
        return value

    @staticmethod
    def _validate_id(value: object) -> str:
        try:
            return _ID.validate_python(value, strict=True)
        except (ValidationError, TypeError) as error:
            raise DispatchObservationInvalidInput("identifier is invalid") from error

    @staticmethod
    def _validate_digest(value: object) -> str:
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(character not in "0123456789abcdef" for character in value)
        ):
            raise DispatchObservationInvalidInput("digest is invalid")
        return value

    @staticmethod
    def _validate_observation(value: FixtureDispatchObservation) -> FixtureDispatchObservation:
        try:
            if not isinstance(value, FixtureDispatchObservation):
                raise TypeError("observation must be a FixtureDispatchObservation")
            strict_value = FixtureDispatchObservation.model_validate(
                value.model_dump(mode="python", warnings=False), strict=True
            )
            return FixtureDispatchObservation.model_validate_json(_canonical(strict_value))
        except (ValidationError, TypeError, ValueError) as error:
            raise DispatchObservationInvalidInput("dispatch observation is invalid") from error

    @staticmethod
    def _datetime_json(value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")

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
            raise StorageUnavailable("observation database is busy or unavailable") from error
        raise StorageCorruptionError("observation database operation failed") from error


__all__ = ["SQLiteFixtureDispatchObservationStore"]
