"""Standalone SQLite persistence for provider invocation plans and responses."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import RunScope, validate_request_lineage
from agent_harness.contracts.common import OpaqueId
from agent_harness.providers import ProviderAdapterResult
from agent_harness.state.execution import ExecutionStore
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.invocations import (
    InvocationStoreConflict,
    ProviderInvocationHistory,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
)

_FORMAT_ID = "agent-harness-provider-invocation-store"
_FORMAT_VERSION = 1
_APPLICATION_ID = 1096111174
_OPAQUE_ID = TypeAdapter(OpaqueId)
_TABLES = {"metadata", "invocations"}
_DDL = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "invocations": (
        "CREATE TABLE invocations (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, request_id TEXT NOT NULL, "
        "plan_json TEXT NOT NULL, record_json TEXT NOT NULL, receipt_digest TEXT, "
        "PRIMARY KEY(project_id, task_id, run_id, attempt_id))"
    ),
}


class SQLiteProviderInvocationStore(ProviderInvocationHistory):
    """Persist invocation history in an explicit database separate from Run storage."""

    def __init__(self, path: Path, execution_store: ExecutionStore, timeout: float = 1.0) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        self._path = path.resolve()
        self._timeout = float(timeout)
        self._execution_store = execution_store
        self._initialize_or_validate()

    def register_invocation(self, plan: ProviderInvocationPlan) -> ProviderInvocationRecord:
        if not isinstance(plan, ProviderInvocationPlan):
            raise TypeError("plan must be a ProviderInvocationPlan")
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
            try:
                receipt = ProviderInvocationReceipt(
                    plan=record.plan, response=response, received_at=datetime.now(UTC)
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
            return receipt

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
            record = self._decode_row(row, stored_key)
            connection.commit()
        self._validate_references(record.plan, stored=True)
        return record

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
        if stored_key != key:
            if not conflict_on_request_mismatch:
                return None
            raise InvocationStoreConflict("Attempt is registered under another request ID")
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
                if app_id == _APPLICATION_ID and version == _FORMAT_VERSION:
                    self._validate_schema(connection, tables, objects)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                for table in ("metadata", "invocations"):
                    connection.execute(_DDL[table])
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?)",
                    (("format_id", _FORMAT_ID), ("format_version", str(_FORMAT_VERSION))),
                )
                connection.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @staticmethod
    def _validate_schema(
        connection: sqlite3.Connection, tables: set[str], objects: set[tuple[str, str]]
    ) -> None:
        if tables != _TABLES or objects != {("table", name) for name in _TABLES}:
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
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate and (
                connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION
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


__all__ = ["SQLiteProviderInvocationStore"]
