"""SQLite persistence for immutable per-Run execution bundle revisions."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    RunScope,
)
from agent_harness.state.execution import (
    ArtifactHistoryError,
    ExecutionRunHistory,
    ExecutionStore,
    ExecutionStoreConflict,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    StoredExecutionBundle,
    validate_execution_write_receipt,
)
from agent_harness.state.interfaces import (
    ConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

_FORMAT_ID = "agent-harness-execution-store"
_FORMAT_VERSION = 1
_APPLICATION_ID = 1096111173
_TABLES = {"metadata", "write_receipts", "run_heads"}
_DDL = {
    "metadata": "CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "write_receipts": (
        "CREATE TABLE write_receipts (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "run_id TEXT NOT NULL, write_id TEXT NOT NULL, storage_revision INTEGER NOT NULL "
        "CHECK(storage_revision > 0), request_json TEXT NOT NULL, receipt_json TEXT NOT NULL, "
        "PRIMARY KEY(project_id, task_id, run_id, write_id), "
        "UNIQUE(project_id, task_id, run_id, storage_revision), "
        "UNIQUE(project_id, task_id, run_id, storage_revision, write_id))"
    ),
    "run_heads": (
        "CREATE TABLE run_heads (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "run_id TEXT NOT NULL, storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), "
        "write_id TEXT NOT NULL, PRIMARY KEY(project_id, task_id, run_id), "
        "FOREIGN KEY(project_id, task_id, run_id, storage_revision, write_id) "
        "REFERENCES write_receipts(project_id, task_id, run_id, storage_revision, write_id))"
    ),
}


class SQLiteExecutionStore(ExecutionStore, ExecutionRunHistory):
    """Persist scoped Run receipts using an explicit path and configuration store."""

    def __init__(
        self, path: Path, configuration_store: ConfigurationStore, timeout: float = 1.0
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        self._path = path.resolve()
        self._timeout = float(timeout)
        self._configuration_store = configuration_store
        self._initialize_or_validate()

    def write_run_bundle(self, request: ExecutionWriteRequest) -> ExecutionWriteReceipt:
        if not isinstance(request, ExecutionWriteRequest):
            raise TypeError("request must be an ExecutionWriteRequest")
        scope = request.bundle.run.scope
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT write_id, storage_revision, request_json, receipt_json FROM write_receipts "
                "WHERE project_id=? AND task_id=? AND run_id=? AND write_id=?",
                (*self._key(scope), request.write_id),
            ).fetchone()
            if existing is not None:
                self._load_scope(connection, scope)
                stored_request, receipt = self._decode_receipt_row(existing, scope)
                if (
                    existing[0] != receipt.write_id
                    or existing[1] != receipt.stored.storage_revision
                ):
                    raise StorageCorruptionError("stored receipt key does not match its payload")
                if stored_request != request:
                    raise ExecutionStoreConflict("write ID already contains a different request")
                return receipt

            history = self._load_scope(connection, scope)
            head = history[0]
            current_revision = None if head is None else head.storage_revision
            if request.expected_revision != current_revision:
                raise ExecutionStoreConflict(
                    "expected Run storage revision is stale or nonconsecutive"
                )
            revision = 1 if current_revision is None else current_revision + 1
            self._validate_snapshot(request.bundle.snapshot)
            if head is not None:
                self._validate_preserved_facts(head.bundle, request.bundle)
            self._validate_prior_artifacts(connection, request.bundle)

            receipt = ExecutionWriteReceipt(
                write_id=request.write_id,
                stored=StoredExecutionBundle(storage_revision=revision, bundle=request.bundle),
                committed_at=datetime.now(UTC),
            )
            validate_execution_write_receipt(request, receipt)
            connection.execute(
                "INSERT INTO write_receipts(project_id, task_id, run_id, write_id, "
                "storage_revision, request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    *self._key(scope),
                    request.write_id,
                    revision,
                    request.model_dump_json(),
                    receipt.model_dump_json(),
                ),
            )
            connection.execute(
                "INSERT INTO run_heads(project_id, task_id, run_id, storage_revision, write_id) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(project_id, task_id, run_id) DO UPDATE "
                "SET storage_revision=excluded.storage_revision, write_id=excluded.write_id",
                (*self._key(scope), revision, request.write_id),
            )
        return receipt

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        with self._connection() as connection:
            connection.execute("BEGIN")
            head, _ = self._load_scope(connection, scope)
            connection.commit()
        return None if head is None else head

    def get_run_revision(
        self, scope: RunScope, storage_revision: int
    ) -> ExecutionWriteReceipt | None:
        if not isinstance(scope, RunScope):
            raise TypeError("scope must be a RunScope")
        _validate_scope(scope)
        if type(storage_revision) is not int:
            raise TypeError("storage_revision must be an integer")
        if storage_revision <= 0:
            raise ValueError("storage_revision must be positive")
        with self._connection() as connection:
            connection.execute("BEGIN")
            _, receipts = self._load_scope(connection, scope)
            connection.commit()
        if storage_revision > len(receipts):
            return None
        return receipts[storage_revision - 1]

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        if not isinstance(reference, ArtifactReference):
            raise TypeError("reference must be an ArtifactReference")
        with self._connection() as connection:
            connection.execute("BEGIN")
            _, receipts = self._load_scope(connection, reference.scope)
            connection.commit()
        for receipt in receipts:
            for artifact in receipt.stored.bundle.artifacts:
                if artifact.artifact_id == reference.artifact_id:
                    if artifact.scope != reference.scope:
                        raise StorageCorruptionError("stored artifact scope does not match its key")
                    return artifact
        return None

    def _validate_snapshot(self, snapshot: ConfigurationSnapshot) -> None:
        stored = self._configuration_store.get_snapshot(
            snapshot.project.project_id, snapshot.snapshot_id
        )
        if stored != snapshot:
            raise ExecutionStoreConflict("pinned configuration snapshot is not stored identically")

    @staticmethod
    def _validate_preserved_facts(previous: ExecutionBundle, current: ExecutionBundle) -> None:
        if previous.snapshot != current.snapshot:
            raise ExecutionStoreConflict("a Run cannot change its pinned configuration snapshot")
        if len(current.steps) < len(previous.steps) or tuple(
            item.step_id for item in current.steps[: len(previous.steps)]
        ) != tuple(item.step_id for item in previous.steps):
            raise ExecutionStoreConflict("a Run cannot remove or reorder recorded Steps")
        appended_steps = current.steps[len(previous.steps) :]
        if len(appended_steps) > 1:
            raise ExecutionStoreConflict("a Run cannot append multiple Steps in one revision")
        if len(current.attempts) < len(previous.attempts) or tuple(
            item.attempt_id for item in current.attempts[: len(previous.attempts)]
        ) != tuple(item.attempt_id for item in previous.attempts):
            raise ExecutionStoreConflict("a Run cannot remove or reorder recorded Attempts")

        current_steps = {item.step_id: item for item in current.steps}
        terminal_step_states = {"COMPLETED", "FAILED", "CANCELLED"}
        terminal_attempt_outcomes = {"SUCCEEDED", "FAILED", "CANCELLED"}
        terminal_run_states = {"COMPLETED", "FAILED", "CANCELLED"}
        for old_step in previous.steps:
            new_step = current_steps[old_step.step_id]
            if (
                new_step.scope,
                new_step.step_id,
                new_step.description,
                new_step.agent_id,
                new_step.created_at,
            ) != (
                old_step.scope,
                old_step.step_id,
                old_step.description,
                old_step.agent_id,
                old_step.created_at,
            ):
                raise ExecutionStoreConflict("a Run cannot change recorded Step identity")
            if old_step.state in terminal_step_states:
                cancel_rewrite = (
                    old_step.state != "CANCELLED"
                    and new_step.state == "CANCELLED"
                    and current.steps[-1].step_id == old_step.step_id
                    and current.run.state not in terminal_run_states
                    and current.task.runner_kind == "PRODUCT"
                    and new_step.end_reason is None
                    and old_step.finished_at is not None
                    and new_step.finished_at is not None
                    and new_step.finished_at >= old_step.finished_at
                    and new_step.updated_at == new_step.finished_at
                    and new_step.updated_at >= old_step.updated_at
                    and all(
                        attempt.outcome in terminal_attempt_outcomes
                        for attempt in current.attempts
                        if attempt.step_id == old_step.step_id
                    )
                )
                if new_step != old_step and not cancel_rewrite:
                    raise ExecutionStoreConflict("a Run cannot rewrite a terminal Step")
            else:
                if new_step.updated_at < old_step.updated_at:
                    raise ExecutionStoreConflict("a Run cannot move a Step update time backwards")
                if (
                    old_step.finished_at is not None
                    and new_step.finished_at != old_step.finished_at
                ):
                    raise ExecutionStoreConflict("a Run cannot erase or change a Step finish fact")
                if old_step.end_reason is not None and new_step.end_reason != old_step.end_reason:
                    raise ExecutionStoreConflict("a Run cannot erase or change a Step end reason")
                if new_step.state not in {
                    old_step.state,
                    "RUNNING" if old_step.state == "PENDING" else old_step.state,
                    "COMPLETED",
                    "FAILED",
                    "CANCELLED",
                }:
                    raise ExecutionStoreConflict("a Run has an unsupported Step state transition")

        current_attempts = {item.attempt_id: item for item in current.attempts}
        for old_attempt in previous.attempts:
            new_attempt = current_attempts[old_attempt.attempt_id]
            if (
                new_attempt.scope,
                new_attempt.attempt_id,
                new_attempt.step_id,
                new_attempt.agent_id,
                new_attempt.provider_id,
                new_attempt.profile_id,
                new_attempt.attempt_number,
                new_attempt.created_at,
            ) != (
                old_attempt.scope,
                old_attempt.attempt_id,
                old_attempt.step_id,
                old_attempt.agent_id,
                old_attempt.provider_id,
                old_attempt.profile_id,
                old_attempt.attempt_number,
                old_attempt.created_at,
            ):
                raise ExecutionStoreConflict("a Run cannot change recorded Attempt identity")
            if new_attempt.updated_at < old_attempt.updated_at:
                raise ExecutionStoreConflict("a Run cannot move an Attempt update time backwards")
            if (
                old_attempt.started_at is not None
                and new_attempt.started_at != old_attempt.started_at
            ):
                raise ExecutionStoreConflict("a Run cannot erase or change an Attempt start fact")
            if (
                old_attempt.finished_at is not None
                and new_attempt.finished_at != old_attempt.finished_at
            ):
                raise ExecutionStoreConflict("a Run cannot erase or change an Attempt finish fact")
            if (
                old_attempt.reconciliation is not None
                and new_attempt.reconciliation != old_attempt.reconciliation
            ):
                raise ExecutionStoreConflict("a Run cannot change Attempt reconciliation evidence")
            if (
                old_attempt.reconciliation is None
                and new_attempt.reconciliation is not None
                and not (old_attempt.outcome == "UNKNOWN" and new_attempt.outcome == "FAILED")
            ):
                raise ExecutionStoreConflict(
                    "Attempt reconciliation can be added only when resolving UNKNOWN"
                )
            if old_attempt.outcome in terminal_attempt_outcomes:
                if new_attempt != old_attempt:
                    raise ExecutionStoreConflict("a Run cannot rewrite a terminal Attempt")
            elif old_attempt.outcome == "UNKNOWN":
                if new_attempt.outcome != "UNKNOWN" and not (
                    old_attempt.reconciliation is None
                    and new_attempt.outcome == "FAILED"
                    and new_attempt.reconciliation is not None
                ):
                    raise ExecutionStoreConflict(
                        "an UNKNOWN Attempt can resolve only with new reconciliation evidence"
                    )
            elif new_attempt.outcome not in {
                old_attempt.outcome,
                "RUNNING" if old_attempt.outcome == "PENDING" else old_attempt.outcome,
                "UNKNOWN",
                "SUCCEEDED",
                "FAILED",
                "CANCELLED",
            }:
                raise ExecutionStoreConflict("a Run has an unsupported Attempt outcome transition")

        appended_attempts = current.attempts[len(previous.attempts) :]
        if len(appended_attempts) > 1:
            raise ExecutionStoreConflict("a Run cannot append multiple Attempts in one revision")
        if appended_steps:
            if any(step.state not in terminal_step_states for step in current.steps[:-1]):
                raise ExecutionStoreConflict(
                    "a Run can append a Step only after prior Steps are terminal"
                )
            if any(
                attempt.outcome not in terminal_attempt_outcomes for attempt in current.attempts
            ):
                raise ExecutionStoreConflict(
                    "a Run can append a Step only after prior Attempts are settled"
                )
        if appended_attempts:
            added = appended_attempts[0]
            if not current.steps or added.step_id != current.steps[-1].step_id:
                raise ExecutionStoreConflict("a new Attempt must target the final current Step")
            if current.steps[-1].state in terminal_step_states:
                raise ExecutionStoreConflict("a new Attempt must target a nonterminal Step")
            if any(
                attempt.outcome not in terminal_attempt_outcomes for attempt in previous.attempts
            ):
                raise ExecutionStoreConflict(
                    "a new Attempt requires every previous Attempt to be settled"
                )
            prior_numbers = [
                item.attempt_number for item in previous.attempts if item.step_id == added.step_id
            ]
            if added.attempt_number != (max(prior_numbers, default=0) + 1):
                raise ExecutionStoreConflict(
                    "a newly appended Attempt must have the next per-Step attempt number"
                )

        current_actions = {item.intent.action_id: item for item in current.actions}
        for old_action in previous.actions:
            new_action = current_actions.get(old_action.intent.action_id)
            if new_action is None or new_action.intent != old_action.intent:
                raise ExecutionStoreConflict(
                    "a Run cannot remove or change a recorded action intent"
                )
            if (
                old_action.dispatched_at is not None
                and new_action.dispatched_at != old_action.dispatched_at
            ):
                raise ExecutionStoreConflict("a Run cannot erase or change a dispatch fact")
            if (
                old_action.finished_at is not None
                and new_action.finished_at != old_action.finished_at
            ):
                raise ExecutionStoreConflict("a Run cannot erase or change a finish fact")
            if not set(old_action.result_artifact_ids).issubset(new_action.result_artifact_ids):
                raise ExecutionStoreConflict("a Run cannot remove a recorded action artifact")
            if old_action.outcome in {"SUCCEEDED", "FAILED", "CANCELLED"} and (
                new_action.outcome != old_action.outcome
            ):
                raise ExecutionStoreConflict("a Run cannot rewrite a terminal action outcome")
            if (
                old_action.outcome == "SUCCEEDED"
                and new_action.result_artifact_ids != old_action.result_artifact_ids
            ):
                raise ExecutionStoreConflict("a Run cannot rewrite a successful action receipt")
        current_artifacts = {item.artifact_id: item for item in current.artifacts}
        for old_artifact in previous.artifacts:
            new_artifact = current_artifacts.get(old_artifact.artifact_id)
            if new_artifact != old_artifact:
                raise ExecutionStoreConflict("a Run cannot remove or change a recorded artifact")

    def _validate_prior_artifacts(
        self, connection: sqlite3.Connection, bundle: ExecutionBundle
    ) -> None:
        local_scope = bundle.run.scope
        references = (*bundle.task.result_artifact_refs, *bundle.task.validation_artifact_refs)
        for reference in references:
            if (
                reference.scope.project_id != local_scope.project_id
                or reference.scope.task_id != local_scope.task_id
            ):
                raise ArtifactHistoryError(
                    "Task artifact reference belongs to another Project or Task"
                )
            if reference.scope == local_scope:
                continue
            if self._find_artifact(connection, reference) is None:
                raise ArtifactHistoryError("Task artifact reference is missing from stored history")

    def _validate_stored_references(
        self, connection: sqlite3.Connection, bundle: ExecutionBundle
    ) -> None:
        for reference in (
            *bundle.task.result_artifact_refs,
            *bundle.task.validation_artifact_refs,
        ):
            if reference.scope != bundle.run.scope:
                if self._find_artifact(connection, reference) is None:
                    raise StorageCorruptionError(
                        "stored Task reference is missing from Run history"
                    )

    def _find_artifact(
        self, connection: sqlite3.Connection, reference: ArtifactReference
    ) -> ArtifactRecord | None:
        _, receipts = self._load_scope(connection, reference.scope, validate_references=False)
        for item in receipts:
            for artifact in item.stored.bundle.artifacts:
                if artifact.artifact_id == reference.artifact_id:
                    if artifact.scope != reference.scope:
                        raise StorageCorruptionError("stored artifact scope does not match its key")
                    return artifact
        return None

    def _load_scope(
        self,
        connection: sqlite3.Connection,
        scope: RunScope,
        *,
        validate_references: bool = True,
    ) -> tuple[StoredExecutionBundle | None, list[ExecutionWriteReceipt]]:
        key = self._key(scope)
        rows = connection.execute(
            "SELECT write_id, storage_revision, request_json, receipt_json FROM write_receipts "
            "WHERE project_id=? AND task_id=? AND run_id=? ORDER BY storage_revision",
            key,
        ).fetchall()
        head = connection.execute(
            "SELECT storage_revision, write_id FROM run_heads "
            "WHERE project_id=? AND task_id=? AND run_id=?",
            key,
        ).fetchone()
        if not rows:
            if head is not None:
                raise StorageCorruptionError("Run head references missing receipts")
            return None, []
        receipts: list[ExecutionWriteReceipt] = []
        previous_bundle: ExecutionBundle | None = None
        for expected_revision, row in enumerate(rows, start=1):
            request, receipt = self._decode_receipt_row(row, scope)
            if request.bundle.run.scope != scope or receipt.stored.scope != scope:
                raise StorageCorruptionError("stored request scope does not match its key")
            if receipt.write_id != row[0] or receipt.stored.storage_revision != row[1]:
                raise StorageCorruptionError("stored receipt key does not match its payload")
            if row[1] != expected_revision:
                raise StorageCorruptionError("Run storage revision history has a gap")
            self._validate_stored_snapshot(receipt.stored.bundle.snapshot)
            if previous_bundle is not None:
                try:
                    self._validate_preserved_facts(previous_bundle, receipt.stored.bundle)
                except ExecutionStoreConflict as error:
                    raise StorageCorruptionError(
                        "stored Run history changes previously recorded facts"
                    ) from error
            previous_bundle = receipt.stored.bundle
            receipts.append(receipt)
        if head is None or head[0] != len(rows) or head[1] != receipts[-1].write_id:
            raise StorageCorruptionError("Run head does not reference the latest receipt")
        if validate_references:
            for stored_receipt in receipts:
                self._validate_stored_references(connection, stored_receipt.stored.bundle)
        return receipts[-1].stored, receipts

    @staticmethod
    def _decode_receipt_row(
        row: sqlite3.Row, scope: RunScope
    ) -> tuple[ExecutionWriteRequest, ExecutionWriteReceipt]:
        try:
            request = ExecutionWriteRequest.model_validate_json(row[2])
            receipt = ExecutionWriteReceipt.model_validate_json(row[3])
            validate_execution_write_receipt(request, receipt)
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored execution receipt is invalid") from error
        if request.bundle.run.scope != scope or receipt.stored.scope != scope:
            raise StorageCorruptionError("stored execution scope does not match its key")
        return request, receipt

    def _validate_stored_snapshot(self, snapshot: ConfigurationSnapshot) -> None:
        stored = self._configuration_store.get_snapshot(
            snapshot.project.project_id, snapshot.snapshot_id
        )
        if stored != snapshot:
            raise StorageCorruptionError(
                "stored execution snapshot does not match configuration history"
            )

    @staticmethod
    def _key(scope: RunScope) -> tuple[str, str, str]:
        return (scope.project_id, scope.task_id, scope.run_id)

    def _initialize_or_validate(self) -> None:
        with self._connection(validate=False) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                app_id = connection.execute("PRAGMA application_id").fetchone()[0]
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                objects = {
                    (r[0], r[1])
                    for r in connection.execute(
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
                for table in ("metadata", "write_receipts", "run_heads"):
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
                        "could not initialize execution database"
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
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate:
                if (
                    connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                    or connection.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION
                ):
                    raise UnsupportedStorageFormat("database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("execution database operation failed") from error
        finally:
            if connection is not None:
                connection.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                self._validate_write_format(connection)
                yield connection
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @staticmethod
    def _validate_write_format(connection: sqlite3.Connection) -> None:
        app_id = connection.execute("PRAGMA application_id").fetchone()[0]
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if app_id != _APPLICATION_ID or version != _FORMAT_VERSION:
            raise UnsupportedStorageFormat("database format identity or version changed")
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(_FORMAT_VERSION)}:
            raise UnsupportedStorageFormat("database format identity or version changed")

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        message = str(error).lower()
        error_code = getattr(error, "sqlite_errorcode", None)
        if (error_code is not None and error_code & 0xFF == sqlite3.SQLITE_FULL) or (
            message.strip() == "database or disk is full"
        ):
            raise StorageUnavailable("execution database is busy or unavailable") from error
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
            raise StorageUnavailable("execution database is busy or unavailable") from error
        raise StorageCorruptionError("execution database operation failed") from error


def _validate_scope(scope: RunScope) -> None:
    try:
        RunScope.model_validate(scope.model_dump())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("scope is invalid") from error


__all__ = ["SQLiteExecutionStore"]
