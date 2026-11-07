"""Standalone SQLite persistence for provider invocation plans and responses."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import ActionIntent, RunScope, validate_request_lineage
from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.providers import ProviderText
from agent_harness.providers import ProviderAdapterResult
from agent_harness.providers.base import LiveActionDecision
from agent_harness.state.execution import ExecutionStore
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.invocations import (
    InvocationStoreConflict,
    LiveActionEntry,
    LiveActionHistory,
    LiveActionJournalStore,
    ProcessUseJournalStore,
    ProviderInvocationHistory,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
    ProviderProcessUseCursor,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseIntent,
    ProviderProcessUsePage,
    ProviderProcessUseRecord,
    ProviderSessionBindingHistory,
    ProviderSessionBindingJournal,
    validate_response_actions,
)

_FORMAT_ID = "agent-harness-provider-invocation-store"
_FORMAT_VERSION = 1  # the fixture-run format; other modules preflight against it
_FORMAT_VERSIONS = (1, 2, 3, 4)
_APPLICATION_ID = 1096111174
_OPAQUE_ID = TypeAdapter(OpaqueId)
_PROVIDER_TEXT = TypeAdapter(ProviderText)
_LIVE_TABLE = "invocation_live_actions"
_TABLES = {"metadata", "invocations"}
_LIVE_TABLES = {*_TABLES, _LIVE_TABLE}
_GENERATION_CAPSULES_TABLE = "generation_capsules"
_PROCESS_USES_TABLE = "provider_process_uses"
_PROCESS_USE_EVENTS_TABLE = "provider_process_use_events"
_V4_TABLES = {
    *_LIVE_TABLES,
    _GENERATION_CAPSULES_TABLE,
    _PROCESS_USES_TABLE,
    _PROCESS_USE_EVENTS_TABLE,
}
_MAX_CAPSULE_BYTES = 1024 * 1024
_MAX_PROCESS_USE_PAYLOAD_BYTES = 1024 * 1024
_MAX_PROCESS_USE_PAGE_SIZE = 256
_DEFAULT_PROCESS_USE_PAGE_SIZE = 64
_SESSION_COLUMN = "provider_session_ref"
_SESSION_COLUMN_DDL = (
    "provider_session_ref TEXT CHECK (provider_session_ref IS NULL OR "
    "(typeof(provider_session_ref) = 'text' AND length(provider_session_ref) BETWEEN 1 AND 512))"
)


def _v3_invocations_ddl() -> str:
    return _DDL["invocations"].replace("PRIMARY KEY(", f"{_SESSION_COLUMN_DDL}, PRIMARY KEY(")


def _v3_migrated_invocations_ddl() -> str:
    return _DDL["invocations"][:-1] + f", {_SESSION_COLUMN_DDL})"


def _normalize_sql_preserving_literals(sql: str) -> str:
    """Fold SQL syntax case and spacing while preserving single-quoted values exactly."""
    normalized: list[str] = []
    in_literal = False
    index = 0
    while index < len(sql):
        character = sql[index]
        if in_literal:
            normalized.append(character)
            if character == "'":
                if index + 1 < len(sql) and sql[index + 1] == "'":
                    normalized.append("'")
                    index += 1
                else:
                    in_literal = False
        elif character == "'":
            normalized.append(character)
            in_literal = True
        elif character.isspace():
            if normalized and normalized[-1] != " ":
                normalized.append(" ")
        else:
            normalized.append(character.upper())
        index += 1
    return "".join(normalized).strip()


_TRIGGERS = {
    "invocation_live_actions_no_update": (
        "CREATE TRIGGER invocation_live_actions_no_update BEFORE UPDATE ON invocation_live_actions "
        "BEGIN SELECT RAISE(ABORT, 'invocation_live_actions is append-only'); END"
    ),
    "invocation_live_actions_no_delete": (
        "CREATE TRIGGER invocation_live_actions_no_delete BEFORE DELETE ON invocation_live_actions "
        "BEGIN SELECT RAISE(ABORT, 'invocation_live_actions is append-only'); END"
    ),
}
_DDL = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "invocations": (
        "CREATE TABLE invocations (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, request_id TEXT NOT NULL, "
        "plan_json TEXT NOT NULL, record_json TEXT NOT NULL, receipt_digest TEXT, "
        "PRIMARY KEY(project_id, task_id, run_id, attempt_id))"
    ),
}
_LIVE_DDL = (
    "CREATE TABLE invocation_live_actions (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
    "run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, "
    "sequence INTEGER NOT NULL CHECK (sequence > 0), "
    "kind TEXT NOT NULL CHECK (kind IN ('INTENT', 'DECISION')), "
    "action_id TEXT NOT NULL, intent_json TEXT NOT NULL, decision_source TEXT, "
    "decision TEXT, reason TEXT, answer_sent_json TEXT, recorded_at TEXT NOT NULL, "
    "PRIMARY KEY(project_id, task_id, run_id, attempt_id, sequence), "
    "UNIQUE(project_id, task_id, run_id, attempt_id, action_id, kind), "
    "FOREIGN KEY(project_id, task_id, run_id, attempt_id) "
    "REFERENCES invocations(project_id, task_id, run_id, attempt_id), "
    "CHECK ((kind = 'INTENT' AND decision_source IS NULL AND decision IS NULL "
    "AND reason IS NULL AND answer_sent_json IS NULL) OR (kind = 'DECISION' "
    "AND decision_source IN ('AUTHORIZER', 'ADAPTER_DECLINED') "
    "AND decision IN ('ALLOW', 'DENY') AND reason IS NOT NULL "
    "AND answer_sent_json IS NOT NULL)))"
)
_GENERATION_CAPSULES_DDL = (
    "CREATE TABLE generation_capsules ("
    "runtime_id TEXT NOT NULL CHECK(typeof(runtime_id)='text' AND "
    "length(runtime_id) BETWEEN 1 AND 64), "
    "generation INTEGER NOT NULL CHECK(typeof(generation)='integer' AND "
    "generation BETWEEN 1 AND 9223372036854775807), "
    "digest TEXT NOT NULL CHECK(typeof(digest)='text' AND length(digest)=64 AND "
    "digest NOT GLOB '*[^0-9a-f]*'), "
    f"payload BLOB NOT NULL CHECK(typeof(payload)='blob' AND "
    f"length(payload) BETWEEN 1 AND {_MAX_CAPSULE_BYTES}), "
    "PRIMARY KEY(runtime_id, generation), UNIQUE(runtime_id, generation, digest))"
)
_PROCESS_USES_DDL = (
    "CREATE TABLE provider_process_uses ("
    "process_use_id TEXT PRIMARY KEY CHECK(typeof(process_use_id)='text' AND "
    "length(process_use_id) BETWEEN 1 AND 64), "
    "runtime_id TEXT NOT NULL CHECK(typeof(runtime_id)='text' AND "
    "length(runtime_id) BETWEEN 1 AND 64), "
    "owner_generation INTEGER NOT NULL CHECK(typeof(owner_generation)='integer' AND "
    "owner_generation BETWEEN 1 AND 9223372036854775807), "
    "capsule_digest TEXT NOT NULL CHECK(typeof(capsule_digest)='text' AND "
    "length(capsule_digest)=64 AND capsule_digest NOT GLOB '*[^0-9a-f]*'), "
    "provider_id TEXT NOT NULL CHECK(typeof(provider_id)='text' AND "
    "length(provider_id) BETWEEN 1 AND 64), "
    "profile_id TEXT NOT NULL CHECK(typeof(profile_id)='text' AND "
    "length(profile_id) BETWEEN 1 AND 64), "
    "unit_name TEXT NOT NULL UNIQUE CHECK(typeof(unit_name)='text' AND "
    "length(unit_name) BETWEEN 1 AND 255), "
    f"intent_payload BLOB NOT NULL CHECK(typeof(intent_payload)='blob' AND "
    f"length(intent_payload) BETWEEN 1 AND {_MAX_PROCESS_USE_PAYLOAD_BYTES}), "
    "intent_digest TEXT NOT NULL CHECK(typeof(intent_digest)='text' AND "
    "length(intent_digest)=64 AND intent_digest NOT GLOB '*[^0-9a-f]*'), "
    "intent_at TEXT NOT NULL CHECK(typeof(intent_at)='text' AND "
    "length(intent_at) BETWEEN 1 AND 64), "
    "FOREIGN KEY(runtime_id, owner_generation, capsule_digest) "
    "REFERENCES generation_capsules(runtime_id, generation, digest))"
)
_PROCESS_USE_EVENTS_DDL = (
    "CREATE TABLE provider_process_use_events ("
    "process_use_id TEXT NOT NULL CHECK(typeof(process_use_id)='text' AND "
    "length(process_use_id) BETWEEN 1 AND 64), "
    "sequence INTEGER NOT NULL CHECK(typeof(sequence)='integer' AND "
    "sequence BETWEEN 1 AND 9223372036854775807), "
    "event_kind TEXT NOT NULL CHECK(typeof(event_kind)='text' AND "
    "event_kind IN ('OBSERVED', 'PROVEN_EMPTY')), "
    f"event_payload BLOB NOT NULL CHECK(typeof(event_payload)='blob' AND "
    f"length(event_payload) BETWEEN 1 AND {_MAX_PROCESS_USE_PAYLOAD_BYTES}), "
    "event_digest TEXT NOT NULL CHECK(typeof(event_digest)='text' AND "
    "length(event_digest)=64 AND event_digest NOT GLOB '*[^0-9a-f]*'), "
    "recorded_at TEXT NOT NULL CHECK(typeof(recorded_at)='text' AND "
    "length(recorded_at) BETWEEN 1 AND 64), "
    "PRIMARY KEY(process_use_id, sequence), FOREIGN KEY(process_use_id) "
    "REFERENCES provider_process_uses(process_use_id))"
)
_V4_INDEXES = {
    "provider_process_uses_generation_idx": (
        "CREATE INDEX provider_process_uses_generation_idx "
        "ON provider_process_uses(runtime_id, owner_generation)"
    ),
    "provider_process_uses_profile_idx": (
        "CREATE INDEX provider_process_uses_profile_idx "
        "ON provider_process_uses(runtime_id, profile_id)"
    ),
}
_V4_TRIGGERS = {
    name: sql
    for table in (
        _GENERATION_CAPSULES_TABLE,
        _PROCESS_USES_TABLE,
        _PROCESS_USE_EVENTS_TABLE,
    )
    for name, sql in (
        (
            f"{table}_no_update",
            f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END",
        ),
        (
            f"{table}_no_delete",
            f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
            f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END",
        ),
    )
}


class SQLiteProviderInvocationStore(
    ProviderInvocationHistory,
    LiveActionHistory,
    LiveActionJournalStore,
    ProviderSessionBindingJournal,
    ProviderSessionBindingHistory,
    ProcessUseJournalStore,
):
    """Persist invocation history in an explicit database separate from Run storage.

    Format version 1 is the plain invocation journal. Version 2 adds live actions. Version 3
    adds a queryable provider session binding. Version 4 adds generation capsules and the frozen
    process-use journal schema. Openers refuse other versions; migration is explicit.
    """

    def __init__(
        self,
        path: Path,
        execution_store: ExecutionStore,
        timeout: float = 1.0,
        *,
        format_version: int = 1,
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        if type(format_version) is not int or format_version not in _FORMAT_VERSIONS:
            raise ValueError("format_version must be 1, 2, 3 or 4")
        self._format_version = format_version
        self._path = path.resolve()
        self._timeout = float(timeout)
        self._execution_store = execution_store
        self._initialize_or_validate()

    def store_generation_capsule(self, runtime_id: str, generation: int, payload: bytes) -> str:
        """Retain bounded opaque ASCII capsule bytes under one immutable generation key."""
        self._require_capsule_key(runtime_id, generation)
        if self._format_version != 4:
            raise UnsupportedStorageFormat("generation capsules require invocation store format 4")
        self._validate_capsule_payload(payload)
        digest = hashlib.sha256(payload).hexdigest()
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT runtime_id, generation, digest, payload FROM generation_capsules "
                "WHERE runtime_id=? AND generation=?",
                (runtime_id, generation),
            ).fetchone()
            if row is not None:
                stored = self._validate_capsule_row(runtime_id, generation, row)
                if stored == payload:
                    return digest
                raise InvocationStoreConflict(
                    "Runtime generation already has a different recovery capsule"
                )
            connection.execute(
                "INSERT INTO generation_capsules(runtime_id, generation, digest, payload) "
                "VALUES (?, ?, ?, ?)",
                (runtime_id, generation, digest, payload),
            )
            retained = connection.execute(
                "SELECT runtime_id, generation, digest, payload FROM generation_capsules "
                "WHERE runtime_id=? AND generation=?",
                (runtime_id, generation),
            ).fetchone()
            if (
                retained is None
                or self._validate_capsule_row(runtime_id, generation, retained) != payload
            ):
                raise StorageCorruptionError("recovery capsule was not retained exactly")
        return digest

    def get_generation_capsule(self, runtime_id: str, generation: int) -> bytes | None:
        """Read and verify one opaque capsule payload and its retained key/digest."""
        self._require_capsule_key(runtime_id, generation)
        if self._format_version != 4:
            raise UnsupportedStorageFormat("generation capsules require invocation store format 4")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT runtime_id, generation, digest, payload FROM generation_capsules "
                "WHERE runtime_id=? AND generation=?",
                (runtime_id, generation),
            ).fetchone()
            return None if row is None else self._validate_capsule_row(runtime_id, generation, row)

    @staticmethod
    def _require_capsule_key(runtime_id: str, generation: int) -> None:
        try:
            _OPAQUE_ID.validate_python(runtime_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("recovery capsule Runtime ID is invalid") from error
        if type(generation) is not int or not 1 <= generation <= 2**63 - 1:
            raise ValueError("recovery capsule generation is invalid")

    @staticmethod
    def _validate_capsule_payload(payload: object) -> bytes:
        if not isinstance(payload, bytes) or not 1 <= len(payload) <= _MAX_CAPSULE_BYTES:
            raise ValueError("recovery capsule payload is outside the supported byte bound")
        try:
            payload.decode("ascii")
        except UnicodeDecodeError as error:
            raise ValueError("recovery capsule payload must be ASCII") from error
        return payload

    @classmethod
    def _validate_capsule_row(cls, runtime_id: str, generation: int, row: sqlite3.Row) -> bytes:
        if row[0] != runtime_id or row[1] != generation:
            raise StorageCorruptionError("stored recovery capsule identity does not match key")
        digest, payload = row[2], row[3]
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
        ):
            raise StorageCorruptionError("stored recovery capsule digest is malformed")
        try:
            checked = cls._validate_capsule_payload(payload)
        except ValueError as error:
            raise StorageCorruptionError("stored recovery capsule payload is malformed") from error
        if hashlib.sha256(checked).hexdigest() != digest:
            raise StorageCorruptionError("stored recovery capsule digest does not match payload")
        return checked

    def create_process_use_intent(
        self, intent: ProviderProcessUseIntent
    ) -> ProviderProcessUseRecord:
        """Atomically retain or exactly replay one immutable process-use intent."""
        self._require_process_use_store()
        validated = self._validate_process_use_intent_input(intent)
        intent_digest = hashlib.sha256(validated.intent_payload).hexdigest()
        with self._transaction() as connection:
            self._check_process_use_foreign_keys(connection)
            row = connection.execute(
                "SELECT process_use_id FROM provider_process_uses WHERE process_use_id=?",
                (validated.process_use_id,),
            ).fetchone()
            if row is not None:
                existing = self._load_process_use(connection, validated.process_use_id)
                if existing is None:
                    raise StorageCorruptionError("process-use intent disappeared")
                if existing.intent == validated and existing.intent_digest == intent_digest:
                    return existing
                raise InvocationStoreConflict("process-use ID already has a different intent")

            unit_row = connection.execute(
                "SELECT process_use_id FROM provider_process_uses WHERE unit_name=?",
                (validated.unit_name,),
            ).fetchone()
            if unit_row is not None:
                existing = self._load_process_use(connection, unit_row[0])
                if existing is None:
                    raise StorageCorruptionError("process-use unit binding disappeared")
                raise InvocationStoreConflict("unit name is already bound to a process use")

            self._validate_process_use_capsule(connection, validated, stored=False)
            try:
                connection.execute(
                    "INSERT INTO provider_process_uses(process_use_id, runtime_id, "
                    "owner_generation, capsule_digest, provider_id, profile_id, unit_name, "
                    "intent_payload, intent_digest, intent_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        validated.process_use_id,
                        validated.runtime_id,
                        validated.owner_generation,
                        validated.capsule_digest,
                        validated.provider_id,
                        validated.profile_id,
                        validated.unit_name,
                        validated.intent_payload,
                        intent_digest,
                        self._process_use_timestamp_text(validated.intent_at),
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise InvocationStoreConflict(
                    "process-use intent conflicts with retained state"
                ) from error
            retained = self._load_process_use(connection, validated.process_use_id)
            if retained is None:
                raise StorageCorruptionError("process-use intent was not retained")
            return retained

    def append_process_use_event(
        self, event: ProviderProcessUseEventInput
    ) -> ProviderProcessUseEvent:
        """Atomically append one legal event or exactly replay its retained row."""
        self._require_process_use_store()
        validated = self._validate_process_use_event_input(event)
        event_digest = hashlib.sha256(validated.event_payload).hexdigest()
        with self._transaction() as connection:
            record = self._load_process_use(connection, validated.process_use_id)
            if record is None:
                raise InvocationStoreConflict("process-use intent is missing")
            if validated.sequence <= len(record.events):
                existing = record.events[validated.sequence - 1]
                if (
                    existing.event_kind == validated.event_kind
                    and existing.event_payload == validated.event_payload
                    and existing.event_digest == event_digest
                    and existing.recorded_at == validated.recorded_at
                ):
                    return existing
                raise InvocationStoreConflict(
                    "process-use event sequence already has different data"
                )
            if validated.sequence != len(record.events) + 1:
                raise InvocationStoreConflict("process-use event sequence is not contiguous")
            if len(record.events) == 1 and (
                record.events[0].event_kind != "OBSERVED" or validated.event_kind != "PROVEN_EMPTY"
            ):
                raise InvocationStoreConflict("process-use event transition is invalid")
            if len(record.events) >= 2 or (
                record.events and record.events[-1].event_kind == "PROVEN_EMPTY"
            ):
                raise InvocationStoreConflict("process-use event history is already terminal")
            try:
                connection.execute(
                    "INSERT INTO provider_process_use_events(process_use_id, sequence, event_kind, "
                    "event_payload, event_digest, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        validated.process_use_id,
                        validated.sequence,
                        validated.event_kind,
                        validated.event_payload,
                        event_digest,
                        self._process_use_timestamp_text(validated.recorded_at),
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise InvocationStoreConflict(
                    "process-use event conflicts with retained state"
                ) from error
            updated = self._load_process_use(connection, validated.process_use_id)
            if updated is None:
                raise StorageCorruptionError("process-use intent disappeared after event append")
            return updated.events[-1]

    def get_process_use(self, process_use_id: str) -> ProviderProcessUseRecord | None:
        """Read one complete process-use and validate its capsule link and full event chain."""
        self._require_process_use_store()
        validated_id = self._validate_process_use_id(process_use_id)
        with self._connection() as connection:
            connection.execute("BEGIN")
            self._check_process_use_foreign_keys(connection)
            result = self._load_process_use(connection, validated_id, check_foreign_keys=False)
            connection.commit()
        return result

    def list_process_uses(
        self,
        runtime_id: str,
        owner_generation: int,
        *,
        limit: int = _DEFAULT_PROCESS_USE_PAGE_SIZE,
        cursor: ProviderProcessUseCursor | None = None,
    ) -> ProviderProcessUsePage:
        """Read a bounded, keyset-paginated generation snapshot of complete process uses."""
        self._require_process_use_store()
        validated_runtime_id = self._validate_process_use_id(runtime_id, label="Runtime ID")
        if type(owner_generation) is not int or not 1 <= owner_generation <= 2**63 - 1:
            raise ValueError("owner_generation is invalid")
        if type(limit) is not int or not 1 <= limit <= _MAX_PROCESS_USE_PAGE_SIZE:
            raise ValueError("limit must be an integer between 1 and 256")
        validated_cursor: ProviderProcessUseCursor | None = None
        if cursor is not None:
            if not isinstance(cursor, ProviderProcessUseCursor):
                raise TypeError("cursor must be a ProviderProcessUseCursor")
            try:
                validated_cursor = ProviderProcessUseCursor.model_validate(
                    cursor.model_dump(mode="python")
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise ValueError("process-use cursor is invalid") from error
            if (
                validated_cursor.runtime_id != validated_runtime_id
                or validated_cursor.owner_generation != owner_generation
            ):
                raise ValueError("process-use cursor does not match the requested generation")

        with self._connection() as connection:
            connection.execute("BEGIN")
            self._check_process_use_foreign_keys(connection)
            current_max_rowid = connection.execute(
                "SELECT COALESCE(MAX(rowid), 0) FROM provider_process_uses"
            ).fetchone()[0]
            if validated_cursor is None:
                snapshot_rowid = current_max_rowid
                after_process_use_id = ""
            else:
                snapshot_rowid = validated_cursor.snapshot_rowid
                after_process_use_id = validated_cursor.after_process_use_id
                if snapshot_rowid > current_max_rowid:
                    raise ValueError("process-use cursor snapshot is from the future")
                anchor = connection.execute(
                    "SELECT rowid FROM provider_process_uses WHERE runtime_id=? "
                    "AND owner_generation=? AND process_use_id=?",
                    (validated_runtime_id, owner_generation, after_process_use_id),
                ).fetchone()
                if anchor is None or anchor[0] > snapshot_rowid:
                    raise ValueError("process-use cursor anchor is unavailable")
            rows = connection.execute(
                "SELECT process_use_id FROM provider_process_uses WHERE runtime_id=? "
                "AND owner_generation=? AND process_use_id>? AND rowid<=? "
                "ORDER BY process_use_id LIMIT ?",
                (
                    validated_runtime_id,
                    owner_generation,
                    after_process_use_id,
                    snapshot_rowid,
                    limit + 1,
                ),
            ).fetchall()
            has_more = len(rows) > limit
            records: list[ProviderProcessUseRecord] = []
            for row in rows[:limit]:
                record = self._load_process_use(connection, row[0], check_foreign_keys=False)
                if record is None:
                    raise StorageCorruptionError("process-use page row disappeared")
                records.append(record)
            next_cursor = None
            if has_more:
                next_cursor = ProviderProcessUseCursor(
                    runtime_id=validated_runtime_id,
                    owner_generation=owner_generation,
                    after_process_use_id=records[-1].intent.process_use_id,
                    snapshot_rowid=snapshot_rowid,
                )
            page = ProviderProcessUsePage(records=tuple(records), next_cursor=next_cursor)
            connection.commit()
            return page

    def _require_process_use_store(self) -> None:
        if self._format_version != 4:
            raise UnsupportedStorageFormat("process-use journal requires invocation store format 4")

    @staticmethod
    def _validate_process_use_id(value: object, *, label: str = "process-use ID") -> str:
        try:
            return _OPAQUE_ID.validate_python(value)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError(f"{label} is invalid") from error

    @staticmethod
    def _validate_process_use_intent_input(
        intent: ProviderProcessUseIntent,
    ) -> ProviderProcessUseIntent:
        if not isinstance(intent, ProviderProcessUseIntent):
            raise TypeError("intent must be a ProviderProcessUseIntent")
        try:
            validated = ProviderProcessUseIntent.model_validate(intent.model_dump(mode="python"))
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("process-use intent is invalid") from error
        SQLiteProviderInvocationStore._validate_process_use_payload(
            validated.intent_payload, "intent"
        )
        return validated

    @staticmethod
    def _validate_process_use_event_input(
        event: ProviderProcessUseEventInput,
    ) -> ProviderProcessUseEventInput:
        if not isinstance(event, ProviderProcessUseEventInput):
            raise TypeError("event must be a ProviderProcessUseEventInput")
        try:
            validated = ProviderProcessUseEventInput.model_validate(event.model_dump(mode="python"))
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("process-use event is invalid") from error
        SQLiteProviderInvocationStore._validate_process_use_payload(
            validated.event_payload, "event"
        )
        return validated

    @staticmethod
    def _validate_process_use_payload(payload: object, label: str) -> bytes:
        if (
            not isinstance(payload, bytes)
            or not 1 <= len(payload) <= _MAX_PROCESS_USE_PAYLOAD_BYTES
        ):
            raise ValueError(f"process-use {label} payload is outside the supported byte bound")
        try:
            text = payload.decode("ascii")

            def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
                result: dict[str, object] = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate JSON key")
                    result[key] = value
                return result

            def reject_constant(value: str) -> object:
                raise ValueError(f"invalid JSON constant: {value}")

            value = json.loads(text, object_pairs_hook=unique_pairs, parse_constant=reject_constant)
            if not isinstance(value, dict):
                raise ValueError("payload root must be a JSON object")
            canonical = json.dumps(
                value,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("ascii")
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
            RecursionError,
            TypeError,
            ValueError,
        ) as error:
            raise ValueError(f"process-use {label} payload is malformed or non-ASCII") from error
        if canonical != payload:
            raise ValueError(f"process-use {label} payload is not canonical")
        return payload

    @staticmethod
    def _process_use_timestamp_text(value: datetime) -> str:
        return value.astimezone(UTC).isoformat()

    @staticmethod
    def _parse_process_use_timestamp(value: object) -> datetime:
        if not isinstance(value, str):
            raise ValueError("timestamp must be text")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as error:
            raise ValueError("timestamp is malformed") from error
        if parsed.tzinfo is None or parsed.astimezone(UTC).isoformat() != value:
            raise ValueError("timestamp is not canonical UTC text")
        return parsed.astimezone(UTC)

    def _validate_process_use_capsule(
        self,
        connection: sqlite3.Connection,
        intent: ProviderProcessUseIntent,
        *,
        stored: bool,
    ) -> None:
        row = connection.execute(
            "SELECT runtime_id, generation, digest, payload FROM generation_capsules "
            "WHERE runtime_id=? AND generation=? AND digest=?",
            (intent.runtime_id, intent.owner_generation, intent.capsule_digest),
        ).fetchone()
        if row is None:
            if stored:
                raise StorageCorruptionError("stored process-use capsule reference is missing")
            raise InvocationStoreConflict("process-use capsule reference is not retained")
        try:
            self._validate_capsule_row(intent.runtime_id, intent.owner_generation, row)
        except StorageCorruptionError:
            if stored:
                raise
            raise

    @staticmethod
    def _check_process_use_foreign_keys(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise StorageCorruptionError("invocation database contains a broken foreign key")

    def _load_process_use(
        self,
        connection: sqlite3.Connection,
        process_use_id: str,
        *,
        check_foreign_keys: bool = True,
    ) -> ProviderProcessUseRecord | None:
        if check_foreign_keys:
            self._check_process_use_foreign_keys(connection)
        row = connection.execute(
            "SELECT process_use_id, runtime_id, owner_generation, capsule_digest, provider_id, "
            "profile_id, unit_name, intent_payload, intent_digest, intent_at "
            "FROM provider_process_uses WHERE process_use_id=?",
            (process_use_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            intent_payload = self._validate_process_use_payload(row[7], "intent")
            if hashlib.sha256(intent_payload).hexdigest() != row[8]:
                raise ValueError("intent digest does not match payload")
            intent = ProviderProcessUseIntent(
                process_use_id=row[0],
                runtime_id=row[1],
                owner_generation=row[2],
                capsule_digest=row[3],
                provider_id=row[4],
                profile_id=row[5],
                unit_name=row[6],
                intent_payload=intent_payload,
                intent_at=self._parse_process_use_timestamp(row[9]),
            )
            self._validate_process_use_capsule(connection, intent, stored=True)
            event_rows = connection.execute(
                "SELECT process_use_id, sequence, event_kind, event_payload, event_digest, "
                "recorded_at FROM provider_process_use_events WHERE process_use_id=? "
                "ORDER BY sequence LIMIT 3",
                (process_use_id,),
            ).fetchall()
            if len(event_rows) > 2:
                raise StorageCorruptionError(
                    "stored process-use record exceeds the two-event limit"
                )
            events: list[ProviderProcessUseEvent] = []
            for event_row in event_rows:
                event_payload = self._validate_process_use_payload(event_row[3], "event")
                if hashlib.sha256(event_payload).hexdigest() != event_row[4]:
                    raise ValueError("event digest does not match payload")
                events.append(
                    ProviderProcessUseEvent(
                        process_use_id=event_row[0],
                        sequence=event_row[1],
                        event_kind=event_row[2],
                        event_payload=event_payload,
                        event_digest=event_row[4],
                        recorded_at=self._parse_process_use_timestamp(event_row[5]),
                    )
                )
            return ProviderProcessUseRecord(
                intent=intent,
                intent_digest=row[8],
                events=tuple(events),
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored process-use record is invalid") from error

    def register_invocation(self, plan: ProviderInvocationPlan) -> ProviderInvocationRecord:
        if not isinstance(plan, ProviderInvocationPlan):
            raise TypeError("plan must be a ProviderInvocationPlan")
        if plan.live_actions != "NONE" and self._format_version < 2:
            raise InvocationStoreConflict("this store format cannot journal live actions")
        with self._transaction() as connection:
            key = plan.key
            row = connection.execute(
                "SELECT request_id, plan_json, record_json, receipt_digest FROM invocations "
                "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
                (*self._scope_key(key), key.attempt_id),
            ).fetchone()
            if row is not None:
                stored_key = self._stored_key(row[0], key)
                record = self._decode_row(row, stored_key)
                self._verify_journal(connection, record)
                if record.plan != plan:
                    raise InvocationStoreConflict(
                        "Attempt already has a different provider invocation plan"
                    )
                self._validate_references(record.plan, stored=True)
                return record
            self._validate_references(plan, stored=False)
            try:
                connection.execute(
                    "INSERT INTO invocations(project_id, task_id, run_id, attempt_id, request_id, "
                    "plan_json, record_json, receipt_digest) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                    (
                        *self._scope_key(key),
                        key.attempt_id,
                        key.request_id,
                        plan.model_dump_json(),
                        ProviderInvocationRecord(
                            plan=plan, registered_at=datetime.now(UTC)
                        ).model_dump_json(),
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise InvocationStoreConflict(
                    "provider invocation identity conflicts with retained history"
                ) from error
            inserted_record = self._load_key(connection, key)
            if inserted_record is None:
                raise StorageCorruptionError("registered invocation was not retained")
            return inserted_record

    def mark_dispatched(self, key: ProviderInvocationKey) -> ProviderInvocationRecord:
        self._require_key(key)
        with self._transaction() as connection:
            record = self._load_key(connection, key)
            if record is None:
                raise InvocationStoreConflict("provider invocation plan is missing")
            self._validate_references(record.plan, stored=True)
            if record.phase != "PLANNED":
                return record
            try:
                updated = ProviderInvocationRecord(
                    plan=record.plan,
                    registered_at=record.registered_at,
                    phase="DISPATCHED",
                    dispatched_at=datetime.now(UTC),
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise StorageUnavailable(
                    "system clock moved backward; dispatch marker was not stored"
                ) from error
            self._save_record(connection, key, updated, None)
            return updated

    def record_response(
        self, key: ProviderInvocationKey, response: ProviderAdapterResult
    ) -> ProviderInvocationReceipt:
        self._require_key(key)
        if not isinstance(response, ProviderAdapterResult):
            raise TypeError("response must be a ProviderAdapterResult")
        with self._transaction() as connection:
            record = self._load_key(connection, key)
            if record is None:
                raise InvocationStoreConflict("provider invocation plan is missing")
            self._validate_references(record.plan, stored=True)
            if record.phase == "PLANNED":
                raise InvocationStoreConflict("provider response cannot precede dispatch marker")
            session_ref = _response_session_ref(response)
            stored_ref = self._session_ref(connection, key)
            if session_ref is not None and stored_ref not in (None, session_ref):
                raise InvocationStoreConflict("provider response session differs from binding")
            try:
                receipt = ProviderInvocationReceipt(
                    plan=record.plan, response=response, received_at=datetime.now(UTC)
                )
                # The journal rows are read in this transaction and passed explicitly.
                validate_response_actions(
                    record.plan, response.actions, self._load_entries(connection, key)
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise InvocationStoreConflict(
                    "provider response conflicts with invocation plan"
                ) from error
            if record.receipt is not None:
                if record.receipt.response != response:
                    raise InvocationStoreConflict(
                        "provider invocation already has a different response"
                    )
                return record.receipt
            try:
                updated = ProviderInvocationRecord(
                    plan=record.plan,
                    registered_at=record.registered_at,
                    phase="RECEIVED",
                    dispatched_at=record.dispatched_at,
                    receipt=receipt,
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise StorageUnavailable(
                    "system clock moved backward; provider response was not stored"
                ) from error
            self._save_record(connection, key, updated, receipt.fingerprint)
            if self._format_version >= 3 and session_ref is not None and stored_ref is None:
                self._write_session_ref(connection, key, session_ref)
            return receipt

    def bind_provider_session(self, key: ProviderInvocationKey, provider_session_ref: str) -> str:
        """Bind the exact open invocation before a turn can start."""
        self._require_key(key)
        ref = _validate_session_ref(provider_session_ref)
        if self._format_version < 3:
            raise InvocationStoreConflict("provider session binding requires store format 3")
        with self._transaction() as connection:
            record = self._load_key(connection, key)
            if record is None:
                raise InvocationStoreConflict("provider invocation plan is missing")
            self._validate_references(record.plan, stored=True)
            if record.phase not in ("PLANNED", "DISPATCHED"):
                raise InvocationStoreConflict("session binding requires an open invocation")
            existing = self._session_ref(connection, key)
            receipt_ref = _receipt_session_ref(record)
            if receipt_ref is not None and receipt_ref != ref:
                raise InvocationStoreConflict("provider session conflicts with retained response")
            if existing is not None and existing != ref:
                raise InvocationStoreConflict("provider invocation already has another session")
            if existing is None:
                self._write_session_ref(connection, key, ref)
            return ref

    def get_provider_session_ref(self, scope: RunScope, attempt_id: str) -> str | None:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        _validate_scope(scope)
        try:
            attempt = _OPAQUE_ID.validate_python(attempt_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("attempt_id is invalid") from error
        if self._format_version < 3:
            raise InvocationStoreConflict("provider session query requires store format 3")
        with self._connection() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT request_id, record_json, provider_session_ref FROM invocations "
                "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
                (*self._scope_key_for(scope), attempt),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            key = self._stored_key(
                row[0],
                ProviderInvocationKey(
                    scope=scope, attempt_id=attempt, request_id=_OPAQUE_ID.validate_python(row[0])
                ),
            )
            record = self._load_key(connection, key)
            ref = self._session_ref(connection, key)
            receipt_ref = None if record is None else _receipt_session_ref(record)
            if record is None or (receipt_ref is not None and ref != receipt_ref):
                raise StorageCorruptionError("provider session column conflicts with receipt")
            connection.commit()
        if record is not None:
            self._validate_references(record.plan, stored=True)
        return ref

    def _session_ref(
        self, connection: sqlite3.Connection, key: ProviderInvocationKey
    ) -> str | None:
        if self._format_version < 3:
            return None
        row = connection.execute(
            "SELECT provider_session_ref FROM invocations WHERE project_id=? AND task_id=? "
            "AND run_id=? AND attempt_id=?",
            (*self._scope_key(key), key.attempt_id),
        ).fetchone()
        if row is None:
            return None
        value = row[0]
        if value is not None:
            try:
                return _validate_session_ref(value)
            except ValueError as error:
                raise StorageCorruptionError(
                    "stored provider session reference is invalid"
                ) from error
        return None

    @staticmethod
    def _write_session_ref(
        connection: sqlite3.Connection, key: ProviderInvocationKey, value: str
    ) -> None:
        result = connection.execute(
            "UPDATE invocations SET provider_session_ref=? WHERE project_id=? AND task_id=? "
            "AND run_id=? AND attempt_id=? AND provider_session_ref IS NULL",
            (value, *SQLiteProviderInvocationStore._scope_key(key), key.attempt_id),
        )
        if result.rowcount != 1:
            raise InvocationStoreConflict("provider session binding was concurrently changed")

    def get_invocation(self, key: ProviderInvocationKey) -> ProviderInvocationRecord | None:
        self._require_key(key)
        with self._connection() as connection:
            connection.execute("BEGIN")
            record = self._load_key(connection, key, conflict_on_request_mismatch=False)
            connection.commit()
        if record is not None:
            self._validate_references(record.plan, stored=True)
        return record

    def get_invocation_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        _validate_scope(scope)
        try:
            validated_attempt_id = _OPAQUE_ID.validate_python(attempt_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("attempt_id is invalid") from error
        with self._connection() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT request_id, plan_json, record_json, receipt_digest FROM invocations "
                "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
                (*self._scope_key_for(scope), validated_attempt_id),
            ).fetchone()
            if row is None:
                connection.commit()
                return None
            try:
                request_id = _OPAQUE_ID.validate_python(row[0])
                stored_key = ProviderInvocationKey(
                    scope=scope, attempt_id=validated_attempt_id, request_id=request_id
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise StorageCorruptionError(
                    "stored provider invocation request ID is invalid"
                ) from error
            record = self._load_key(connection, stored_key)
            connection.commit()
        if record is None:
            raise StorageCorruptionError("provider invocation disappeared during scoped lookup")
        self._validate_references(record.plan, stored=True)
        return record

    def record_live_intent(
        self, key: ProviderInvocationKey, intent: ActionIntent
    ) -> LiveActionEntry:
        """Append the INTENT row of a provider-requested action; committed on return."""
        self._require_key(key)
        if not isinstance(intent, ActionIntent):
            raise TypeError("intent must be an ActionIntent")
        with self._transaction() as connection:
            record, entries = self._journal_target(connection, key)
            for existing in entries:
                if existing.kind == "INTENT" and existing.intent.action_id == intent.action_id:
                    if existing.intent != intent:
                        raise InvocationStoreConflict("journal already has a different intent")
                    return existing
            self._require_open_journal(record)
            entry = self._new_entry(entries, "INTENT", intent, None)
            self._append_entry(connection, key, record, entries, entry)
            return entry

    def record_live_decision(
        self, key: ProviderInvocationKey, intent: ActionIntent, decision: LiveActionDecision
    ) -> LiveActionEntry:
        """Append the DECISION row for a journaled intent; committed on return."""
        self._require_key(key)
        if not isinstance(intent, ActionIntent):
            raise TypeError("intent must be an ActionIntent")
        if not isinstance(decision, LiveActionDecision):
            raise TypeError("decision must be a LiveActionDecision")
        with self._transaction() as connection:
            record, entries = self._journal_target(connection, key)
            for existing in entries:
                if existing.kind == "DECISION" and existing.intent.action_id == intent.action_id:
                    if existing.intent != intent or existing.decision != decision:
                        raise InvocationStoreConflict("journal already has a different decision")
                    return existing
            self._require_open_journal(record)
            entry = self._new_entry(entries, "DECISION", intent, decision)
            self._append_entry(connection, key, record, entries, entry)
            return entry

    def get_live_actions(self, key: ProviderInvocationKey) -> tuple[LiveActionEntry, ...]:
        self._require_key(key)
        with self._connection() as connection:
            connection.execute("BEGIN")
            record = self._load_key(connection, key, conflict_on_request_mismatch=False)
            entries = () if record is None else self._load_entries(connection, key)
            connection.commit()
        return entries

    def get_live_actions_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> tuple[LiveActionEntry, ...]:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        _validate_scope(scope)
        try:
            validated_attempt_id = _OPAQUE_ID.validate_python(attempt_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("attempt_id is invalid") from error
        with self._connection() as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT request_id FROM invocations "
                "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
                (*self._scope_key_for(scope), validated_attempt_id),
            ).fetchone()
            if row is None:
                connection.commit()
                return ()
            try:
                key = ProviderInvocationKey(
                    scope=scope,
                    attempt_id=validated_attempt_id,
                    request_id=_OPAQUE_ID.validate_python(row[0]),
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise StorageCorruptionError(
                    "stored provider invocation request ID is invalid"
                ) from error
            entries = self._load_entries(connection, key)
            connection.commit()
        return entries

    def _journal_target(
        self, connection: sqlite3.Connection, key: ProviderInvocationKey
    ) -> tuple[ProviderInvocationRecord, tuple[LiveActionEntry, ...]]:
        if self._format_version < 2:
            raise InvocationStoreConflict("this store format cannot journal live actions")
        record = self._load_key(connection, key)
        if record is None:
            raise InvocationStoreConflict("provider invocation plan is missing")
        self._validate_references(record.plan, stored=True)
        if record.plan.live_actions != "PROVIDER_REQUESTED":
            raise InvocationStoreConflict("invocation plan does not allow live actions")
        return record, self._load_entries(connection, key)

    @staticmethod
    def _require_open_journal(record: ProviderInvocationRecord) -> None:
        if record.phase == "PLANNED":
            raise InvocationStoreConflict("live action cannot precede the dispatch marker")
        if record.phase == "RECEIVED":
            raise InvocationStoreConflict("the response is retained; the journal is closed")

    @staticmethod
    def _new_entry(
        entries: tuple[LiveActionEntry, ...],
        kind: str,
        intent: ActionIntent,
        decision: LiveActionDecision | None,
    ) -> LiveActionEntry:
        try:
            return LiveActionEntry.model_validate(
                {
                    "sequence": len(entries) + 1,
                    "kind": kind,
                    "intent": intent,
                    "decision": decision,
                    "recorded_at": datetime.now(UTC),
                }
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise InvocationStoreConflict("live action journal row is invalid") from error

    def _append_entry(
        self,
        connection: sqlite3.Connection,
        key: ProviderInvocationKey,
        record: ProviderInvocationRecord,
        entries: tuple[LiveActionEntry, ...],
        entry: LiveActionEntry,
    ) -> None:
        try:
            validate_response_actions(record.plan, (), (*entries, entry))
        except ValueError as error:
            raise InvocationStoreConflict("live action conflicts with the journal") from error
        decision = entry.decision
        try:
            connection.execute(
                "INSERT INTO invocation_live_actions(project_id, task_id, run_id, attempt_id, "
                "sequence, kind, action_id, intent_json, decision_source, decision, reason, "
                "answer_sent_json, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    *self._scope_key(key),
                    key.attempt_id,
                    entry.sequence,
                    entry.kind,
                    entry.intent.action_id,
                    entry.intent.model_dump_json(),
                    None if decision is None else decision.source,
                    None if decision is None else ("ALLOW" if decision.allowed else "DENY"),
                    None if decision is None else decision.reason,
                    None if decision is None else decision.answer_json,
                    entry.recorded_at.isoformat(),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise InvocationStoreConflict("live action conflicts with the journal") from error

    def _load_entries(
        self, connection: sqlite3.Connection, key: ProviderInvocationKey
    ) -> tuple[LiveActionEntry, ...]:
        if self._format_version < 2:
            return ()
        rows = connection.execute(
            "SELECT sequence, kind, action_id, intent_json, decision_source, decision, reason, "
            "answer_sent_json, recorded_at FROM invocation_live_actions "
            "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=? ORDER BY sequence",
            (*self._scope_key(key), key.attempt_id),
        ).fetchall()
        entries: list[LiveActionEntry] = []
        for row in rows:
            try:
                intent = ActionIntent.model_validate_json(row[3])
                decision = None
                if row[1] == "DECISION":
                    decision = LiveActionDecision(
                        source=row[4],
                        allowed=row[5] == "ALLOW",
                        reason=row[6],
                        answer_json=row[7],
                    )
                entry = LiveActionEntry.model_validate(
                    {
                        "sequence": row[0],
                        "kind": row[1],
                        "intent": intent,
                        "decision": decision,
                        "recorded_at": datetime.fromisoformat(row[8]),
                    }
                )
            except (ValidationError, ValueError, TypeError) as error:
                raise StorageCorruptionError("stored live action journal row is invalid") from error
            if row[2] != intent.action_id:
                raise StorageCorruptionError("stored live action ID does not match its intent")
            entries.append(entry)
        return tuple(entries)

    def _verify_journal(
        self, connection: sqlite3.Connection, record: ProviderInvocationRecord
    ) -> None:
        """Fail closed when stored journal rows or a stored receipt contradict each other."""
        if self._format_version < 2:
            if record.plan.live_actions != "NONE":
                raise StorageCorruptionError("stored invocation needs a live action journal")
            return
        entries = self._load_entries(connection, record.key)
        actions = () if record.receipt is None else record.receipt.response.actions
        try:
            validate_response_actions(record.plan, actions, entries)
        except ValueError as error:
            raise StorageCorruptionError(
                "stored live action journal contradicts the invocation"
            ) from error

    def _validate_references(self, plan: ProviderInvocationPlan, *, stored: bool) -> None:
        key = plan.key
        try:
            stored_run = self._execution_store.get_run_bundle(key.scope)
        except StorageUnavailable:
            raise
        except StorageError as error:
            if stored:
                raise StorageCorruptionError(
                    "stored invocation Run reference is unavailable"
                ) from error
            raise InvocationStoreConflict("invocation Run reference is unavailable") from error
        if stored_run is None:
            error_type = StorageCorruptionError if stored else InvocationStoreConflict
            raise error_type("invocation Run bundle is missing")
        bundle = stored_run.bundle
        attempt = next(
            (item for item in bundle.attempts if item.attempt_id == key.attempt_id), None
        )
        try:
            if attempt is None:
                raise ValueError("Attempt is missing")
            validate_request_lineage(plan.request, bundle.snapshot, attempt)
        except (ValueError, TypeError) as error:
            error_type = StorageCorruptionError if stored else InvocationStoreConflict
            raise error_type("invocation request does not match stored Run lineage") from error
        actions = {item.intent.action_id: item.intent for item in bundle.actions}
        if any(actions.get(item.action_id) != item for item in plan.actions):
            error_type = StorageCorruptionError if stored else InvocationStoreConflict
            raise error_type("planned ActionIntent is not journaled in the Run bundle")

    def _load_key(
        self,
        connection: sqlite3.Connection,
        key: ProviderInvocationKey,
        *,
        conflict_on_request_mismatch: bool = True,
    ) -> ProviderInvocationRecord | None:
        row = connection.execute(
            "SELECT request_id, plan_json, record_json, receipt_digest FROM invocations "
            "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
            (*self._scope_key(key), key.attempt_id),
        ).fetchone()
        if row is None:
            other = connection.execute(
                "SELECT 1 FROM invocations WHERE project_id=? AND task_id=? AND run_id=? "
                "AND attempt_id=? AND request_id<>?",
                (*self._scope_key(key), key.attempt_id, key.request_id),
            ).fetchone()
            if other is not None:
                raise InvocationStoreConflict("Attempt is registered under another request ID")
            return None
        stored_key = self._stored_key(row[0], key)
        record = self._decode_row(row, stored_key)
        if self._format_version >= 3:
            stored_ref = self._session_ref(connection, stored_key)
            receipt_ref = _receipt_session_ref(record)
            if receipt_ref is not None and stored_ref != receipt_ref:
                raise StorageCorruptionError("provider session column conflicts with receipt")
        if stored_key != key:
            if not conflict_on_request_mismatch:
                return None
            raise InvocationStoreConflict("Attempt is registered under another request ID")
        self._verify_journal(connection, record)
        return record

    @staticmethod
    def _stored_key(request_id: object, requested: ProviderInvocationKey) -> ProviderInvocationKey:
        try:
            return ProviderInvocationKey(
                scope=requested.scope,
                attempt_id=requested.attempt_id,
                request_id=_OPAQUE_ID.validate_python(request_id),
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError(
                "stored provider invocation request ID is invalid"
            ) from error

    @staticmethod
    def _decode_row(row: sqlite3.Row, key: ProviderInvocationKey) -> ProviderInvocationRecord:
        try:
            plan = ProviderInvocationPlan.model_validate_json(row[1])
            record = ProviderInvocationRecord.model_validate_json(row[2])
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored provider invocation record is invalid") from error
        if plan != record.plan or record.key != key or plan.key != key:
            raise StorageCorruptionError("stored provider invocation key does not match payload")
        digest = None if record.receipt is None else record.receipt.fingerprint
        if digest != row[3]:
            raise StorageCorruptionError("stored provider response digest does not match payload")
        if (record.phase == "RECEIVED") != (row[3] is not None):
            raise StorageCorruptionError("stored provider response marker is inconsistent")
        return record

    @staticmethod
    def _save_record(
        connection: sqlite3.Connection,
        key: ProviderInvocationKey,
        record: ProviderInvocationRecord,
        digest: str | None,
    ) -> None:
        connection.execute(
            "UPDATE invocations SET record_json=?, receipt_digest=? WHERE project_id=? "
            "AND task_id=? AND run_id=? AND attempt_id=?",
            (
                record.model_dump_json(),
                digest,
                *SQLiteProviderInvocationStore._scope_key(key),
                key.attempt_id,
            ),
        )

    def _initialize_or_validate(self) -> None:
        with self._connection(validate=False) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                objects = {
                    (row[0], row[1])
                    for row in connection.execute(
                        "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                    )
                }
                tables = {name for kind, name in objects if kind == "table"}
                if app_id == _APPLICATION_ID and version == self._format_version:
                    self._validate_format(connection, tables, objects, self._format_version)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                for table in ("metadata", "invocations"):
                    ddl = _DDL[table]
                    if self._format_version >= 3 and table == "invocations":
                        ddl = _v3_invocations_ddl()
                    connection.execute(ddl)
                if self._format_version >= 2:
                    connection.execute(_LIVE_DDL)
                    for trigger in _TRIGGERS.values():
                        connection.execute(trigger)
                if self._format_version == 4:
                    connection.execute(_GENERATION_CAPSULES_DDL)
                    connection.execute(_PROCESS_USES_DDL)
                    connection.execute(_PROCESS_USE_EVENTS_DDL)
                    for index in _V4_INDEXES.values():
                        connection.execute(index)
                    for trigger in _V4_TRIGGERS.values():
                        connection.execute(trigger)
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(self._format_version))),
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={self._format_version}")
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @staticmethod
    def _validate_schema(
        connection: sqlite3.Connection, tables: set[str], objects: set[tuple[str, str]]
    ) -> None:
        """Validate a version-1 database (also used by fixture restart and preflight)."""
        SQLiteProviderInvocationStore._validate_format(connection, tables, objects, 1)

    @staticmethod
    def _validate_format(
        connection: sqlite3.Connection,
        tables: set[str],
        objects: set[tuple[str, str]],
        version: int,
    ) -> None:
        live = version >= 2
        expected_tables = _V4_TABLES if version == 4 else _LIVE_TABLES if live else _TABLES
        expected_sql: dict[tuple[str, str], str] = {
            ("table", name): ddl for name, ddl in _DDL.items()
        }
        if live:
            expected_sql[("table", _LIVE_TABLE)] = _LIVE_DDL
            expected_sql.update({("trigger", name): sql for name, sql in _TRIGGERS.items()})
        if version == 4:
            expected_sql.update(
                {
                    ("table", _GENERATION_CAPSULES_TABLE): _GENERATION_CAPSULES_DDL,
                    ("table", _PROCESS_USES_TABLE): _PROCESS_USES_DDL,
                    ("table", _PROCESS_USE_EVENTS_TABLE): _PROCESS_USE_EVENTS_DDL,
                }
            )
            expected_sql.update({("index", name): sql for name, sql in _V4_INDEXES.items()})
            expected_sql.update({("trigger", name): sql for name, sql in _V4_TRIGGERS.items()})
        if tables != expected_tables or objects != set(expected_sql):
            raise UnsupportedStorageFormat("database schema has unexpected objects")
        for (kind, name), ddl in expected_sql.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type=? AND name=?", (kind, name)
            ).fetchone()
            expected = ddl
            if version == 4 and kind == "table" and name == "invocations":
                allowed = {
                    _normalize_sql_preserving_literals(value)
                    for value in (_v3_invocations_ddl(), _v3_migrated_invocations_ddl())
                }
            elif version >= 3 and kind == "table" and name == "invocations":
                allowed = {
                    " ".join(value.split()).upper()
                    for value in (_v3_invocations_ddl(), _v3_migrated_invocations_ddl())
                }
            elif version == 4:
                allowed = {_normalize_sql_preserving_literals(expected)}
            else:
                allowed = {" ".join(expected.split()).upper()}
            if row is None:
                actual_sql = None
            elif version == 4:
                actual_sql = _normalize_sql_preserving_literals(row[0])
            else:
                actual_sql = " ".join(row[0].split()).upper()
            if row is None or actual_sql not in allowed:
                raise UnsupportedStorageFormat("database table constraints are unsupported")
        if version == 4 and connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise StorageCorruptionError("invocation database contains a broken foreign key")
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(version)}:
            raise UnsupportedStorageFormat("database format metadata is unsupported")

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate and (
                connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0] != self._format_version
            ):
                raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            message = str(error).lower()
            if "not a database" in message:
                raise UnsupportedStorageFormat("file is not a supported SQLite database") from error
            error_code = getattr(error, "sqlite_errorcode", None)
            if (
                error_code is not None and error_code & 0xFF == sqlite3.SQLITE_FULL
            ) or message.strip() == "database or disk is full":
                raise StorageUnavailable(
                    "provider invocation database is full or unavailable"
                ) from error
            if any(
                token in message
                for token in (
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
                raise StorageUnavailable(
                    "provider invocation database is busy or unavailable"
                ) from error
            raise StorageCorruptionError("provider invocation database operation failed") from error
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("provider invocation database operation failed") from error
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
    def _require_key(key: ProviderInvocationKey) -> None:
        if not isinstance(key, ProviderInvocationKey):
            raise TypeError("key must be a ProviderInvocationKey")

    @staticmethod
    def _scope_key(key: ProviderInvocationKey) -> tuple[str, str, str]:
        return key.scope.project_id, key.scope.task_id, key.scope.run_id

    @staticmethod
    def _scope_key_for(scope: RunScope) -> tuple[str, str, str]:
        return scope.project_id, scope.task_id, scope.run_id


def _validate_scope(scope: RunScope) -> None:
    try:
        RunScope.model_validate(scope.model_dump())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("scope is invalid") from error


def _validate_session_ref(value: object) -> str:
    try:
        return _PROVIDER_TEXT.validate_python(value)
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("provider_session_ref is invalid") from error


def _response_session_ref(response: ProviderAdapterResult) -> str | None:
    result = response.exchange.result
    return None if result is None else result.provider_session_ref


def _receipt_session_ref(record: ProviderInvocationRecord) -> str | None:
    if record.receipt is None:
        return None
    return _response_session_ref(record.receipt.response)


def migrate_provider_invocation_store_v2_to_v3(
    path: Path, execution_store: ExecutionStore, *, timeout: float = 1.0
) -> int:
    """Explicitly add queryable session bindings to one validated v2 store."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError("migration path must be an absolute pathlib.Path")
    try:
        details = path.lstat()
        resolved = path.resolve(strict=True)
    except FileNotFoundError as error:
        raise ValueError("migration database must already exist") from error
    except OSError as error:
        raise StorageUnavailable("provider invocation database is busy or unavailable") from error
    if path != resolved or stat.S_ISLNK(details.st_mode) or not stat.S_ISREG(details.st_mode):
        raise ValueError("migration path must be a canonical regular database file")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("timeout must be finite and between 0 and 30 seconds")
    validator = object.__new__(SQLiteProviderInvocationStore)
    validator._format_version = 2
    validator._path = resolved
    validator._timeout = float(timeout)
    validator._execution_store = execution_store
    migrated = 0
    with validator._connection(validate=False) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            app_id = connection.execute("PRAGMA application_id").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            tables = {name for kind, name in objects if kind == "table"}
            if app_id != _APPLICATION_ID or version != 2:
                raise UnsupportedStorageFormat("database is not the supported invocation v2 format")
            validator._validate_format(connection, tables, objects, 2)
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageCorruptionError("invocation database contains a broken foreign key")
            bindings: list[str | None] = []
            rows = connection.execute(
                "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, "
                "record_json, receipt_digest FROM invocations "
                "ORDER BY project_id, task_id, run_id, attempt_id"
            ).fetchall()
            # Keep the raw payloads as proof that migration changes only the additive column.
            original_payloads = tuple(tuple(row) for row in rows)
            original_live_actions = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
                    "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
                    "FROM invocation_live_actions "
                    "ORDER BY project_id, task_id, run_id, attempt_id, sequence"
                )
            )
            for row in rows:
                scope = RunScope(project_id=row[0], task_id=row[1], run_id=row[2])
                key = ProviderInvocationKey(scope=scope, attempt_id=row[3], request_id=row[4])
                record = validator._decode_row(row[4:], key)
                validator._validate_references(record.plan, stored=True)
                validator._verify_journal(connection, record)
                ref = _receipt_session_ref(record)
                if ref is not None:
                    _validate_session_ref(ref)
                bindings.append(ref)
            connection.execute(f"ALTER TABLE invocations ADD COLUMN {_SESSION_COLUMN_DDL}")
            for row, binding in zip(rows, bindings, strict=True):
                if binding is not None:
                    connection.execute(
                        "UPDATE invocations SET provider_session_ref=? WHERE project_id=? "
                        "AND task_id=? AND run_id=? AND attempt_id=?",
                        (binding, *row[:4]),
                    )
                    migrated += 1
            result = connection.execute(
                "UPDATE metadata SET value='3' WHERE key='format_version' AND value='2'"
            )
            if result.rowcount != 1:
                raise StorageCorruptionError("invocation migration metadata is inconsistent")
            connection.execute("PRAGMA user_version=3")
            validator._format_version = 3
            migrated_objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            migrated_tables = {name for kind, name in migrated_objects if kind == "table"}
            validator._validate_format(connection, migrated_tables, migrated_objects, 3)
            after = connection.execute(
                "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, "
                "record_json, receipt_digest FROM invocations "
                "ORDER BY project_id, task_id, run_id, attempt_id"
            ).fetchall()
            if tuple(tuple(row) for row in after) != original_payloads:
                raise StorageCorruptionError("invocation migration changed retained payload bytes")
            after_rows = connection.execute(
                "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, "
                "record_json, receipt_digest, provider_session_ref FROM invocations "
                "ORDER BY project_id, task_id, run_id, attempt_id"
            ).fetchall()
            for row in after_rows:
                key = ProviderInvocationKey(
                    scope=RunScope(project_id=row[0], task_id=row[1], run_id=row[2]),
                    attempt_id=row[3],
                    request_id=row[4],
                )
                record = validator._decode_row(row[4:8], key)
                validator._validate_references(record.plan, stored=True)
                validator._verify_journal(connection, record)
                ref = None if row[8] is None else _validate_session_ref(row[8])
                if ref != _receipt_session_ref(record):
                    raise StorageCorruptionError("migrated session binding does not match receipt")
            migrated_live_actions = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
                    "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
                    "FROM invocation_live_actions "
                    "ORDER BY project_id, task_id, run_id, attempt_id, sequence"
                )
            )
            if migrated_live_actions != original_live_actions:
                raise StorageCorruptionError("invocation migration changed live-action history")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageCorruptionError(
                    "migrated invocation database has a broken foreign key"
                )
            connection.commit()
        except sqlite3.OperationalError as error:
            if connection.in_transaction:
                connection.rollback()
            raise StorageUnavailable("provider invocation migration failed") from error
        except sqlite3.DatabaseError as error:
            if connection.in_transaction:
                connection.rollback()
            raise StorageCorruptionError("provider invocation migration failed") from error
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
    return migrated


def migrate_provider_invocation_store_v3_to_v4(
    path: Path, execution_store: ExecutionStore, *, timeout: float = 1.0
) -> None:
    """Explicitly add the complete capsule and process-use schema to one validated v3 store."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError("migration path must be an absolute pathlib.Path")
    try:
        details = path.lstat()
        resolved = path.resolve(strict=True)
    except FileNotFoundError as error:
        raise ValueError("migration database must already exist") from error
    except OSError as error:
        raise StorageUnavailable("provider invocation database is busy or unavailable") from error
    if path != resolved or stat.S_ISLNK(details.st_mode) or not stat.S_ISREG(details.st_mode):
        raise ValueError("migration path must be a canonical regular database file")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("timeout must be finite and between 0 and 30 seconds")
    validator = object.__new__(SQLiteProviderInvocationStore)
    validator._format_version = 3
    validator._path = resolved
    validator._timeout = float(timeout)
    validator._execution_store = execution_store
    with validator._connection(validate=False) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            app_id = connection.execute("PRAGMA application_id").fetchone()[0]
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            tables = {name for kind, name in objects if kind == "table"}
            if app_id != _APPLICATION_ID or version != 3:
                raise UnsupportedStorageFormat("database is not the supported invocation v3 format")
            validator._validate_format(connection, tables, objects, 3)
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageCorruptionError("invocation database contains a broken foreign key")

            rows = connection.execute(
                "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, "
                "record_json, receipt_digest, provider_session_ref FROM invocations "
                "ORDER BY project_id, task_id, run_id, attempt_id"
            ).fetchall()
            original_invocations = tuple(tuple(row) for row in rows)
            original_live_actions = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
                    "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
                    "FROM invocation_live_actions "
                    "ORDER BY project_id, task_id, run_id, attempt_id, sequence"
                )
            )
            for row in rows:
                scope = RunScope(project_id=row[0], task_id=row[1], run_id=row[2])
                key = ProviderInvocationKey(scope=scope, attempt_id=row[3], request_id=row[4])
                record = validator._decode_row(row[4:8], key)
                validator._validate_references(record.plan, stored=True)
                validator._verify_journal(connection, record)
                stored_ref = None if row[8] is None else _validate_session_ref(row[8])
                receipt_ref = _receipt_session_ref(record)
                if receipt_ref is not None and stored_ref != receipt_ref:
                    raise StorageCorruptionError(
                        "provider session column conflicts with invocation receipt"
                    )

            connection.execute(_GENERATION_CAPSULES_DDL)
            connection.execute(_PROCESS_USES_DDL)
            connection.execute(_PROCESS_USE_EVENTS_DDL)
            for ddl in _V4_INDEXES.values():
                connection.execute(ddl)
            for ddl in _V4_TRIGGERS.values():
                connection.execute(ddl)
            result = connection.execute(
                "UPDATE metadata SET value='4' WHERE key='format_version' AND value='3'"
            )
            if result.rowcount != 1:
                raise StorageCorruptionError("invocation migration metadata is inconsistent")
            connection.execute("PRAGMA user_version=4")
            validator._format_version = 4
            migrated_objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            migrated_tables = {name for kind, name in migrated_objects if kind == "table"}
            validator._validate_format(connection, migrated_tables, migrated_objects, 4)
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise StorageCorruptionError(
                    "migrated invocation database has a broken foreign key"
                )

            after_invocations = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT project_id, task_id, run_id, attempt_id, request_id, plan_json, "
                    "record_json, receipt_digest, provider_session_ref FROM invocations "
                    "ORDER BY project_id, task_id, run_id, attempt_id"
                )
            )
            if after_invocations != original_invocations:
                raise StorageCorruptionError(
                    "invocation migration changed retained invocation bytes"
                )
            for row in rows:
                scope = RunScope(project_id=row[0], task_id=row[1], run_id=row[2])
                key = ProviderInvocationKey(scope=scope, attempt_id=row[3], request_id=row[4])
                record = validator._decode_row(row[4:8], key)
                validator._validate_references(record.plan, stored=True)
                validator._verify_journal(connection, record)
                stored_ref = None if row[8] is None else _validate_session_ref(row[8])
                receipt_ref = _receipt_session_ref(record)
                if receipt_ref is not None and stored_ref != receipt_ref:
                    raise StorageCorruptionError(
                        "provider session column conflicts with invocation receipt"
                    )
            migrated_live_actions = tuple(
                tuple(row)
                for row in connection.execute(
                    "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
                    "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
                    "FROM invocation_live_actions "
                    "ORDER BY project_id, task_id, run_id, attempt_id, sequence"
                )
            )
            if migrated_live_actions != original_live_actions:
                raise StorageCorruptionError("invocation migration changed live-action history")
            connection.commit()
        except sqlite3.OperationalError as error:
            if connection.in_transaction:
                connection.rollback()
            raise StorageUnavailable("provider invocation migration failed") from error
        except sqlite3.DatabaseError as error:
            if connection.in_transaction:
                connection.rollback()
            raise StorageCorruptionError("provider invocation migration failed") from error
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise


__all__ = [
    "SQLiteProviderInvocationStore",
    "migrate_provider_invocation_store_v2_to_v3",
    "migrate_provider_invocation_store_v3_to_v4",
]
