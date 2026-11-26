"""SQLite persistence for one scoped current Task and its immutable receipts."""

from __future__ import annotations

import hashlib
import math
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, cast

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import (
    ArtifactRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    OpaqueId,
    RunScope,
    TaskRecord,
)
from agent_harness.contracts.evaluation import (
    decode_change_report,
    decode_evaluation_report,
    decode_review_report,
    product_task_input_sha256,
    task_evaluation_input_sha256,
)
from agent_harness.state.artifacts import ArtifactContentStore, read_verified_artifact
from agent_harness.state.execution import (
    ArtifactHistoryError,
    ExecutionRunHistory,
    ExecutionStore,
    ExecutionWriteReceipt,
    StoredExecutionBundle,
)
from agent_harness.state.interfaces import (
    ConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.invocations import ProviderInvocationHistory, ProviderInvocationRecord
from agent_harness.state.tasks import (
    RUN_STATE_ATTEMPT_OUTCOME,
    ProductRunViolation,
    StoredTaskRecord,
    TaskClosureEvaluation,
    TaskClosureEvidence,
    TaskClosurePortsMissing,
    TaskHeadPage,
    TaskHeadSummary,
    TaskKey,
    TaskPage,
    TaskPageCursor,
    TaskReferenceError,
    TaskReviewDecision,
    TaskStore,
    TaskStoreConflict,
    TaskStoreMigrationReceipt,
    TaskWriteReceipt,
    TaskWriteRequest,
    _task_created_at_us,
    derive_product_attempt_evidence,
    immutable_task_inputs,
    reference_key,
    task_references,
    validate_reference_append,
    validate_reference_categories,
    validate_task_shape,
    validate_task_transition,
    validate_task_write_receipt,
)

_FORMAT_ID = "agent-harness-task-store"
_FORMAT_VERSION_V1 = 1
_FORMAT_VERSION = 2
_APPLICATION_ID = 1096111177
_MAX_TASK_PAGE_SIZE = 128
_MIN_SIGNED_64 = -(2**63)
_MAX_SIGNED_64 = 2**63 - 1
_MAX_METADATA_KEY_BYTES = 64
_MAX_METADATA_VALUE_BYTES = 128
_MAX_JSON_BYTES = 1_048_576
_MAX_REPORT_BYTES = 1_048_576
_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_TABLES = {"metadata", "write_receipts", "task_heads"}
_COMMON_DDL = {
    "metadata": (
        "CREATE TABLE metadata (key TEXT PRIMARY KEY "
        "CHECK(length(CAST(key AS BLOB)) <= 64), value TEXT NOT NULL "
        "CHECK(length(CAST(value AS BLOB)) <= 128))"
    ),
    "write_receipts": (
        "CREATE TABLE write_receipts (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
        "write_id TEXT NOT NULL, storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), "
        "request_json TEXT NOT NULL CHECK(length(CAST(request_json AS BLOB)) <= 1048576), "
        "receipt_json TEXT NOT NULL CHECK(length(CAST(receipt_json AS BLOB)) <= 1048576), "
        "PRIMARY KEY(project_id, task_id, write_id), "
        "UNIQUE(project_id, task_id, storage_revision), "
        "UNIQUE(project_id, task_id, storage_revision, write_id))"
    ),
}
_TASK_HEADS_V1_DDL = (
    "CREATE TABLE task_heads (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
    "storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), write_id TEXT NOT NULL, "
    "PRIMARY KEY(project_id, task_id), "
    "FOREIGN KEY(project_id, task_id, storage_revision, write_id) REFERENCES "
    "write_receipts(project_id, task_id, storage_revision, write_id))"
)
_TASK_HEADS_V2_DDL = (
    "CREATE TABLE task_heads (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
    "storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), write_id TEXT NOT NULL, "
    "created_at_us INTEGER NOT NULL, PRIMARY KEY(project_id, task_id), "
    "FOREIGN KEY(project_id, task_id, storage_revision, write_id) REFERENCES "
    "write_receipts(project_id, task_id, storage_revision, write_id))"
)
_V1_DDL = {**_COMMON_DDL, "task_heads": _TASK_HEADS_V1_DDL}
_DDL = {
    **_COMMON_DDL,
    "task_heads": _TASK_HEADS_V2_DDL,
}
_TASK_HEADS_V2_INDEX = "task_heads_project_created_task"
_INDEX_DDL = {
    _TASK_HEADS_V2_INDEX: (
        "CREATE INDEX task_heads_project_created_task "
        "ON task_heads(project_id, created_at_us, task_id)"
    )
}
_V2_REPLACEMENT_TABLE = "task_heads_v2_replacement"
_V2_REPLACEMENT_DDL = _TASK_HEADS_V2_DDL.replace(
    "CREATE TABLE task_heads ", f"CREATE TABLE {_V2_REPLACEMENT_TABLE} ", 1
)
_OPAQUE_ID_ADAPTER = TypeAdapter(OpaqueId)


class SQLiteTaskStore(TaskStore):
    """Persist current Task authority separately from per-Run execution history."""

    def __init__(
        self,
        path: Path,
        configuration_store: ConfigurationStore,
        execution_store: ExecutionStore,
        *,
        invocation_history: ProviderInvocationHistory | None = None,
        content_store: ArtifactContentStore | None = None,
        timeout: float = 1.0,
    ) -> None:
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        timeout = _validate_timeout(timeout)
        self._path = path.resolve()
        self._timeout = timeout
        self._configuration_store = configuration_store
        self._execution_store = execution_store
        self._invocation_history = invocation_history
        self._content_store = content_store
        self._initialize_or_validate()

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        valid_key = _validate_key(key)
        with self._connection() as connection:
            connection.execute("BEGIN")
            head, _ = self._load_scope(connection, valid_key)
            connection.commit()
        return None if head is None else head.stored

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None:
        valid_key = _validate_key(key)
        if type(revision) is not int or revision <= 0:
            raise ValueError("revision must be a positive integer")
        with self._connection() as connection:
            connection.execute("BEGIN")
            _, selected = self._load_scope(connection, valid_key, revision=revision)
            connection.commit()
        return selected

    def list_project_tasks(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskPage:
        valid_project_id = _validate_project_id(project_id)
        if type(page_size) is not int or not 1 <= page_size <= _MAX_TASK_PAGE_SIZE:
            raise ValueError("page_size must be an integer from 1 through 128")
        valid_after: TaskPageCursor | None = None
        if after is not None:
            if not isinstance(after, TaskPageCursor):
                raise TypeError("after must be a TaskPageCursor or None")
            try:
                valid_after = TaskPageCursor.model_validate_json(after.model_dump_json())
            except (ValidationError, ValueError, TypeError) as error:
                raise ValueError("Task page cursor is invalid") from error
            if valid_after.project_id != valid_project_id:
                raise ValueError("Task page cursor belongs to another Project")

        with self._connection() as connection:
            connection.execute("BEGIN")
            if valid_after is None:
                rows = connection.execute(
                    "SELECT task_id, created_at_us FROM task_heads WHERE project_id=? "
                    "ORDER BY created_at_us, task_id LIMIT ?",
                    (valid_project_id, page_size + 1),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT task_id, created_at_us FROM task_heads WHERE project_id=? "
                    "AND (created_at_us, task_id) > (?, ?) "
                    "ORDER BY created_at_us, task_id LIMIT ?",
                    (
                        valid_project_id,
                        valid_after.created_at_us,
                        valid_after.task_id,
                        page_size + 1,
                    ),
                ).fetchall()

            for row in rows:
                if (
                    type(row[0]) is not str
                    or type(row[1]) is not int
                    or not _MIN_SIGNED_64 <= row[1] <= _MAX_SIGNED_64
                ):
                    raise StorageCorruptionError("Task page index key is malformed")
                try:
                    TaskKey(project_id=valid_project_id, task_id=row[0])
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError("Task page index key is malformed") from error

            selected_rows = rows[:page_size]
            items: list[StoredTaskRecord] = []
            for task_id, indexed_created_at_us in selected_rows:
                key = TaskKey(project_id=valid_project_id, task_id=task_id)
                head, _ = self._load_scope(connection, key)
                if head is None:
                    raise StorageCorruptionError("Task page index references missing receipts")
                expected_created_at_us = _task_created_at_us(head.stored.task.created_at)
                if indexed_created_at_us != expected_created_at_us:
                    raise StorageCorruptionError("Task page index key does not match its Task")
                items.append(head.stored)

            next_cursor: TaskPageCursor | None = None
            if len(rows) > page_size and selected_rows:
                last_task_id, last_created_at_us = selected_rows[-1]
                next_cursor = TaskPageCursor(
                    project_id=valid_project_id,
                    created_at_us=last_created_at_us,
                    task_id=last_task_id,
                )
            page = TaskPage(items=tuple(items), next_cursor=next_cursor)
            connection.commit()
        return page

    def list_project_task_heads(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskHeadPage:
        """Read current Task head receipts for discovery only.

        This skips history replay and configuration, execution, and artifact validation.
        Callers must load each Task with get_task before acting on it.
        """
        receipts, next_cursor = self._list_project_task_head_receipts(
            project_id, after=after, page_size=page_size
        )
        items = tuple(
            TaskHeadSummary(
                key=stored.key, runner_kind=stored.task.runner_kind, state=stored.task.state
            )
            for stored in (receipt.stored for receipt in receipts)
        )
        return TaskHeadPage(items=items, next_cursor=next_cursor)

    def list_project_task_head_records(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskPage:
        """Read current Task records for display without history replay or cross-store validation.

        Use get_task for a verified read.
        """
        receipts, next_cursor = self._list_project_task_head_receipts(
            project_id, after=after, page_size=page_size
        )
        items = tuple(receipt.stored for receipt in receipts)
        return TaskPage(items=items, next_cursor=next_cursor)

    def _list_project_task_head_receipts(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> tuple[list[TaskWriteReceipt], TaskPageCursor | None]:
        valid_project_id = _validate_project_id(project_id)
        if type(page_size) is not int or not 1 <= page_size <= _MAX_TASK_PAGE_SIZE:
            raise ValueError("page_size must be an integer from 1 through 128")
        valid_after: TaskPageCursor | None = None
        if after is not None:
            if not isinstance(after, TaskPageCursor):
                raise TypeError("after must be a TaskPageCursor or None")
            try:
                valid_after = TaskPageCursor.model_validate_json(after.model_dump_json())
            except (ValidationError, ValueError, TypeError) as error:
                raise ValueError("Task page cursor is invalid") from error
            if valid_after.project_id != valid_project_id:
                raise ValueError("Task page cursor belongs to another Project")

        query = (
            "SELECT task_id, created_at_us, storage_revision, write_id "
            "FROM task_heads WHERE project_id=? "
        )
        params: tuple[str | int, ...] = (valid_project_id,)
        if valid_after is not None:
            query += "AND (created_at_us, task_id) > (?, ?) "
            params += (valid_after.created_at_us, valid_after.task_id)

        with self._connection() as connection:
            connection.execute("BEGIN")
            rows = connection.execute(
                query + "ORDER BY created_at_us, task_id LIMIT ?", (*params, page_size + 1)
            ).fetchall()
            keys: list[TaskKey] = []
            for task_id, created_at_us, _, _ in rows:
                if (
                    type(task_id) is not str
                    or type(created_at_us) is not int
                    or not _MIN_SIGNED_64 <= created_at_us <= _MAX_SIGNED_64
                ):
                    raise StorageCorruptionError("Task page index key is malformed")
                try:
                    keys.append(TaskKey(project_id=valid_project_id, task_id=task_id))
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError("Task page index key is malformed") from error

            receipts: list[TaskWriteReceipt] = []
            for key, (_, created_at_us, storage_revision, write_id) in zip(
                keys[:page_size], rows[:page_size], strict=True
            ):
                if type(storage_revision) is not int or type(write_id) is not str:
                    raise StorageCorruptionError("stored Task head is malformed")
                payload = connection.execute(
                    "SELECT request_json, receipt_json FROM write_receipts "
                    "WHERE project_id=? AND task_id=? AND storage_revision=? AND write_id=?",
                    (*_key_tuple(key), storage_revision, write_id),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("Task page index references missing receipts")
                _, receipt = _decode_row(payload, key)
                if (
                    receipt.write_id != write_id
                    or receipt.stored.storage_revision != storage_revision
                ):
                    raise StorageCorruptionError("stored Task head does not match its receipt")
                task = receipt.stored.task
                if created_at_us != _task_created_at_us(task.created_at):
                    raise StorageCorruptionError("Task page index key does not match its Task")
                receipts.append(receipt)

            next_cursor: TaskPageCursor | None = None
            if len(rows) > page_size:
                last_task_id, last_created_at_us, _, _ = rows[page_size - 1]
                next_cursor = TaskPageCursor(
                    project_id=valid_project_id,
                    created_at_us=last_created_at_us,
                    task_id=last_task_id,
                )
            connection.commit()
        return receipts, next_cursor

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt:
        valid_request = _validate_request(request)
        key = TaskKey(project_id=valid_request.task.project_id, task_id=valid_request.task.task_id)
        request_json = valid_request.model_dump_json()
        if len(request_json.encode("utf-8")) > _MAX_JSON_BYTES:
            raise ValueError("Task write request exceeds the storage bound")

        with self._transaction() as connection:
            current, replay = self._load_scope(connection, key, write_id=valid_request.write_id)
            if replay is not None:
                row_request = self._request_for_receipt(connection, key, replay)
                if row_request != valid_request:
                    raise TaskStoreConflict("write ID already contains a different Task request")
                return replay

            current_revision = None if current is None else current.stored.storage_revision
            if valid_request.expected_revision != current_revision:
                raise TaskStoreConflict("expected Task revision is stale or nonconsecutive")
            next_revision = 1 if current_revision is None else current_revision + 1
            try:
                validate_task_shape(
                    valid_request.task,
                    valid_request.current_run,
                    initial=current is None,
                    closure=valid_request.closure,
                    evaluation_plan_sha256=valid_request.evaluation_plan_sha256,
                    review=valid_request.review,
                )
                validate_reference_categories(valid_request.task)
                if current is None:
                    self._validate_configuration(valid_request.task, stored=False)
                else:
                    validate_task_transition(current.stored, valid_request)
                    validate_reference_append(current.stored.task, valid_request.task)
                    self._validate_configuration(valid_request.task, stored=False)
                self._validate_run_binding(
                    valid_request.task,
                    valid_request.current_run,
                    stored=False,
                )
                self._validate_references(valid_request.task, stored=False)
                self._validate_review(
                    valid_request.task,
                    valid_request.current_run,
                    valid_request.review,
                    introduced=valid_request.review is not None
                    and (current is None or current.stored.review is None),
                    stored=False,
                )
                if valid_request.closure is not None:
                    self._validate_closure(
                        valid_request.task,
                        valid_request.current_run,
                        valid_request.closure,
                        valid_request.review,
                        stored=False,
                    )
            except TaskStoreConflict:
                raise

            committed_at = datetime.now(UTC)
            if current is not None and committed_at < current.committed_at:
                raise TaskStoreConflict("system clock moved backward; Task write was not stored")
            receipt = TaskWriteReceipt(
                write_id=valid_request.write_id,
                stored=StoredTaskRecord(
                    storage_revision=next_revision,
                    task=valid_request.task,
                    current_run=valid_request.current_run,
                    evaluation_plan_sha256=valid_request.evaluation_plan_sha256,
                    closure=valid_request.closure,
                    review=valid_request.review,
                ),
                reason=valid_request.reason,
                committed_at=committed_at,
            )
            validate_task_write_receipt(valid_request, receipt)
            receipt_json = receipt.model_dump_json()
            if len(receipt_json.encode("utf-8")) > _MAX_JSON_BYTES:
                raise ValueError("Task write receipt exceeds the storage bound")
            connection.execute(
                "INSERT INTO write_receipts(project_id, task_id, write_id, storage_revision, "
                "request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    *_key_tuple(key),
                    valid_request.write_id,
                    next_revision,
                    request_json,
                    receipt_json,
                ),
            )
            connection.execute(
                "INSERT INTO task_heads(project_id, task_id, storage_revision, write_id, "
                "created_at_us) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id, task_id) DO UPDATE SET "
                "storage_revision=excluded.storage_revision, write_id=excluded.write_id, "
                "created_at_us=excluded.created_at_us",
                (
                    *_key_tuple(key),
                    next_revision,
                    valid_request.write_id,
                    _task_created_at_us(valid_request.task.created_at),
                ),
            )
        return receipt

    def _load_scope(
        self,
        connection: sqlite3.Connection,
        key: TaskKey,
        *,
        write_id: str | None = None,
        revision: int | None = None,
    ) -> tuple[TaskWriteReceipt | None, TaskWriteReceipt | None]:
        summaries = connection.execute(
            "SELECT write_id, storage_revision, typeof(request_json), "
            "length(CAST(request_json AS BLOB)), typeof(receipt_json), "
            "length(CAST(receipt_json AS BLOB)) FROM write_receipts "
            "WHERE project_id=? AND task_id=? ORDER BY storage_revision",
            _key_tuple(key),
        )
        previous: TaskWriteReceipt | None = None
        selected: TaskWriteReceipt | None = None
        review_introduced = False
        selected_review_introduced = False
        count = 0
        for summary in summaries:
            count += 1
            row_write_id, row_revision, request_type, request_size, receipt_type, receipt_size = (
                summary
            )
            if (
                type(row_write_id) is not str
                or type(row_revision) is not int
                or request_type != "text"
                or receipt_type != "text"
                or type(request_size) is not int
                or type(receipt_size) is not int
                or request_size < 0
                or receipt_size < 0
            ):
                raise StorageCorruptionError("stored Task receipt metadata is malformed")
            if request_size > _MAX_JSON_BYTES or receipt_size > _MAX_JSON_BYTES:
                raise StorageCorruptionError("stored Task receipt exceeds the format bound")
            expected_revision = count
            if row_revision != expected_revision:
                raise StorageCorruptionError("Task receipt history has a revision gap")
            payload = connection.execute(
                "SELECT request_json, receipt_json FROM write_receipts "
                "WHERE project_id=? AND task_id=? AND write_id=?",
                (*_key_tuple(key), row_write_id),
            ).fetchone()
            if payload is None or type(payload[0]) is not str or type(payload[1]) is not str:
                raise StorageCorruptionError("stored Task receipt payload is malformed")
            request, receipt = _decode_row(payload, key)
            if (
                request.write_id != row_write_id
                or receipt.write_id != row_write_id
                or receipt.stored.storage_revision != row_revision
            ):
                raise StorageCorruptionError("stored Task receipt key does not match its payload")
            try:
                validate_task_write_receipt(request, receipt)
                validate_task_shape(
                    receipt.stored.task,
                    receipt.stored.current_run,
                    initial=previous is None,
                    closure=receipt.stored.closure,
                    evaluation_plan_sha256=receipt.stored.evaluation_plan_sha256,
                    review=receipt.stored.review,
                )
                validate_reference_categories(receipt.stored.task)
                if previous is not None:
                    validate_task_transition(previous.stored, request)
                    validate_reference_append(previous.stored.task, receipt.stored.task)
                    if receipt.committed_at < previous.committed_at:
                        raise ValueError("Task receipt commit time moved backward")
            except TaskReferenceError as error:
                raise StorageCorruptionError("stored Task references do not resolve") from error
            except TaskStoreConflict as error:
                raise StorageCorruptionError(
                    "stored Task history contains an unsupported transition"
                ) from error
            except ValueError as error:
                raise StorageCorruptionError("stored Task receipt is inconsistent") from error

            review_introduced = receipt.stored.review is not None and (
                previous is None or previous.stored.review is None
            )
            previous = receipt
            if (write_id is not None and row_write_id == write_id) or (
                revision is not None and row_revision == revision
            ):
                selected = receipt
                selected_review_introduced = review_introduced

        head_row = connection.execute(
            "SELECT storage_revision, write_id FROM task_heads WHERE project_id=? AND task_id=?",
            _key_tuple(key),
        ).fetchone()
        if previous is None:
            if head_row is not None:
                raise StorageCorruptionError("Task head references missing receipts")
            return None, None
        if (
            head_row is None
            or type(head_row[0]) is not int
            or type(head_row[1]) is not str
            or head_row[0] != previous.stored.storage_revision
            or head_row[1] != previous.write_id
        ):
            raise StorageCorruptionError("Task head does not reference the latest receipt")

        receipts_to_validate = []
        if selected is not None and selected is not previous:
            receipts_to_validate.append((selected, selected_review_introduced))
        receipts_to_validate.append((previous, review_introduced))
        for receipt, introduced in receipts_to_validate:
            stored = receipt.stored
            try:
                self._validate_configuration(stored.task, stored=True)
                self._validate_run_binding(
                    stored.task,
                    stored.current_run,
                    stored=True,
                )
                self._validate_references(stored.task, stored=True)
                self._validate_review(
                    stored.task,
                    stored.current_run,
                    stored.review,
                    introduced=introduced,
                    stored=True,
                )
                if stored.closure is not None:
                    self._validate_closure(
                        stored.task,
                        stored.current_run,
                        stored.closure,
                        stored.review,
                        stored=True,
                    )
            except TaskReferenceError as error:
                raise StorageCorruptionError("stored Task references do not resolve") from error
            except TaskStoreConflict as error:
                raise StorageCorruptionError(
                    "stored Task history contains an unsupported transition"
                ) from error
            except ValueError as error:
                raise StorageCorruptionError("stored Task receipt is inconsistent") from error

        return previous, selected

    def _request_for_receipt(
        self, connection: sqlite3.Connection, key: TaskKey, receipt: TaskWriteReceipt
    ) -> TaskWriteRequest:
        row = connection.execute(
            "SELECT request_json FROM write_receipts "
            "WHERE project_id=? AND task_id=? AND write_id=?",
            (*_key_tuple(key), receipt.write_id),
        ).fetchone()
        if row is None or type(row[0]) is not str:
            raise StorageCorruptionError("stored Task request is missing")
        try:
            return TaskWriteRequest.model_validate_json(row[0])
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored Task request is invalid") from error

    def _validate_configuration(self, task: TaskRecord, *, stored: bool) -> ConfigurationSnapshot:
        snapshot = self._configuration_store.get_snapshot(task.project_id, task.snapshot_id)
        if snapshot is None:
            if stored:
                raise StorageCorruptionError("stored Task configuration snapshot is missing")
            raise TaskReferenceError("Task configuration snapshot is missing")
        try:
            valid_snapshot = ConfigurationSnapshot.model_validate_json(snapshot.model_dump_json())
            project = self._configuration_store.get_project_revision(
                task.project_id, valid_snapshot.project.config_revision
            )
        except (ValidationError, ValueError, TypeError) as error:
            if stored:
                raise StorageCorruptionError("stored Task configuration is invalid") from error
            raise TaskReferenceError("Task configuration is invalid") from error
        if (
            valid_snapshot.snapshot_id != task.snapshot_id
            or valid_snapshot.project.project_id != task.project_id
            or project != valid_snapshot.project
        ):
            if stored:
                raise StorageCorruptionError("stored Task configuration identity changed")
            raise TaskReferenceError("Task configuration identity does not match")
        return valid_snapshot

    def _validate_run_binding(
        self,
        task: TaskRecord,
        current_run: RunScope | None,
        *,
        stored: bool,
    ) -> None:
        if current_run is None:
            return
        key_matches = (
            current_run.project_id == task.project_id and current_run.task_id == task.task_id
        )
        if not key_matches:
            if stored:
                raise StorageCorruptionError("stored selected Run has a different Task scope")
            raise TaskStoreConflict("selected Run must belong to this Project and Task")
        bundle = self._execution_store.get_run_bundle(current_run)
        if bundle is None:
            if stored:
                raise StorageCorruptionError(
                    "stored selected Run is missing from execution history"
                )
            raise TaskReferenceError("selected Run is missing from execution history")
        try:
            valid_bundle = StoredExecutionBundle.model_validate_json(bundle.model_dump_json())
        except (AttributeError, ValidationError, ValueError, TypeError) as error:
            if stored:
                raise StorageCorruptionError("stored selected Run is invalid") from error
            raise TaskReferenceError("selected Run is invalid") from error
        snapshot = self._validate_configuration(task, stored=stored)
        if (
            valid_bundle.scope != current_run
            or valid_bundle.bundle.run.scope != current_run
            or valid_bundle.bundle.snapshot != snapshot
            or valid_bundle.bundle.run.snapshot_id != task.snapshot_id
            or immutable_task_inputs(valid_bundle.bundle.task) != immutable_task_inputs(task)
        ):
            if stored:
                raise StorageCorruptionError("stored selected Run does not match Task inputs")
            raise TaskReferenceError("selected Run does not match Task inputs and configuration")

    def _validate_references(self, task: TaskRecord, *, stored: bool) -> None:
        distinct: dict[tuple[str, str, str, str], ArtifactRecord] = {}
        for reference in task_references(task):
            key = reference_key(reference)
            if key in distinct:
                continue
            artifact = self._execution_store.get_artifact(reference)
            if artifact is None:
                if stored:
                    raise StorageCorruptionError("stored Task artifact is missing from history")
                raise TaskReferenceError("Task artifact is missing from execution history")
            try:
                valid_artifact = ArtifactRecord.model_validate_json(artifact.model_dump_json())
            except (AttributeError, ValidationError, ValueError, TypeError) as error:
                if stored:
                    raise StorageCorruptionError(
                        "stored Task artifact metadata is invalid"
                    ) from error
                raise TaskReferenceError("Task artifact metadata is invalid") from error
            if (
                valid_artifact.artifact_id != reference.artifact_id
                or valid_artifact.scope != reference.scope
            ):
                if stored:
                    raise StorageCorruptionError("stored Task artifact identity does not match")
                raise TaskReferenceError("Task artifact identity does not match history")
            distinct[key] = valid_artifact

    def _validate_review(
        self,
        task: TaskRecord,
        current_run: RunScope | None,
        review: TaskReviewDecision | None,
        *,
        introduced: bool,
        stored: bool,
    ) -> None:
        """The review judges completed work; its result artifact is pinned by digest."""
        if review is None:
            return
        if introduced and current_run is not None:
            self._validate_review_run(current_run, stored=stored)
        artifact = self._execution_store.get_artifact(review.result_artifact)
        if artifact is None:
            if stored:
                raise StorageCorruptionError("stored review result is missing from history")
            raise TaskReferenceError("review result artifact is missing from execution history")
        try:
            valid = ArtifactRecord.model_validate_json(artifact.model_dump_json())
        except (AttributeError, ValidationError, ValueError, TypeError) as error:
            if stored:
                raise StorageCorruptionError("stored review result metadata is invalid") from error
            raise TaskReferenceError("review result artifact metadata is invalid") from error
        if (
            valid.artifact_id != review.result_artifact.artifact_id
            or valid.scope != review.result_artifact.scope
            or valid.content_sha256 != review.result_artifact_sha256
        ):
            if stored:
                raise StorageCorruptionError("stored review result does not match its decision")
            raise TaskReferenceError("review decision does not match the result artifact")
        if introduced:
            self._validate_review_head(review, stored=stored)

    def _validate_review_head(self, review: TaskReviewDecision, *, stored: bool) -> None:
        """A review is stored only if its result decodes as a change report with the same head."""
        if self._content_store is None:
            raise TaskClosurePortsMissing("a review decision needs the artifact content port")
        try:
            content = read_verified_artifact(
                review.result_artifact, self._execution_store, self._content_store
            )
            change = decode_change_report(content)
        except (TypeError, ValueError, ArtifactHistoryError, StorageCorruptionError) as error:
            message = "the reviewed result is not a readable change report"
            if stored:
                raise StorageCorruptionError(f"stored review: {message}") from error
            raise TaskReferenceError(message) from error
        if change.head_commit_id != review.head_commit_id:
            message = "the review head commit differs from the head commit of the result"
            if stored:
                raise StorageCorruptionError(f"stored review: {message}")
            raise TaskReferenceError(message)

    def _validate_review_run(self, current_run: RunScope, *, stored: bool) -> None:
        """A review is recorded only on completed work: every Step and Attempt terminal, the
        last Step COMPLETED and the Run open (on a read, the Run may since have COMPLETED)."""
        head = self._execution_store.get_run_bundle(current_run)
        if head is None:
            message = "the reviewed Run is missing from execution history"
            if stored:
                raise StorageCorruptionError(message)
            raise TaskReferenceError(message)
        bundle = head.bundle
        reason: str | None = None
        if not bundle.steps or bundle.steps[-1].state != "COMPLETED":
            reason = "a review needs the last Step COMPLETED"
        elif any(step.state not in _TERMINAL_STATES for step in bundle.steps):
            reason = "a review needs every Step terminal"
        elif any(
            attempt.outcome not in {"SUCCEEDED", "FAILED", "CANCELLED"}
            for attempt in bundle.attempts
        ):
            reason = "a review needs every Attempt terminal"
        elif bundle.run.state in {"FAILED", "CANCELLED"} or (
            not stored and bundle.run.state in _TERMINAL_STATES
        ):
            reason = "a review needs an open Run"
        if reason is not None:
            if stored:
                raise StorageCorruptionError(
                    f"stored review does not follow completed work: {reason}"
                )
            raise TaskStoreConflict(reason)

    def _closure_ports(
        self,
    ) -> tuple[ExecutionRunHistory, ProviderInvocationHistory, ArtifactContentStore]:
        run_history = getattr(self._execution_store, "get_run_revision", None)
        if (
            not callable(run_history)
            or self._invocation_history is None
            or self._content_store is None
        ):
            raise TaskClosurePortsMissing(
                "Task closure evidence needs the execution revision, invocation and content ports"
            )
        return (
            cast(ExecutionRunHistory, self._execution_store),
            self._invocation_history,
            self._content_store,
        )

    def _validate_closure(
        self,
        task: TaskRecord,
        current_run: RunScope | None,
        closure: TaskClosureEvidence,
        review: TaskReviewDecision | None,
        *,
        stored: bool,
    ) -> None:
        """Verify every closure binding against the pinned immutable facts."""
        if current_run is None:
            _closure_failure(stored, "closure evidence requires a selected Run")
        run_history, invocation_history, content_store = self._closure_ports()

        # Binding 1: the pinned Run revision, current on a new write.
        revision = run_history.get_run_revision(current_run, closure.run_storage_revision)
        if revision is None:
            _closure_failure(stored, "pinned Run revision is missing from execution history")
        try:
            valid_revision = ExecutionWriteReceipt.model_validate_json(revision.model_dump_json())
        except (AttributeError, ValidationError, ValueError, TypeError) as error:
            _closure_failure(stored, "pinned Run revision is invalid", cause=error)
        if (
            valid_revision.stored.storage_revision != closure.run_storage_revision
            or valid_revision.stored.scope != current_run
        ):
            _closure_failure(stored, "pinned Run revision does not match the closure")
        bundle = valid_revision.stored.bundle
        run = bundle.run
        if run.state != closure.run_state or run.finished_at is None:
            _closure_failure(stored, "pinned Run revision state does not match the closure")
        if not stored:
            head = self._execution_store.get_run_bundle(current_run)
            if (
                head is None
                or head.storage_revision != closure.run_storage_revision
                or head.bundle != bundle
            ):
                _closure_failure(stored, "pinned Run revision is not the current Run head")
        if run.updated_at > task.updated_at:
            _closure_failure(stored, "closing Task update precedes the pinned Run", claim=True)

        if task.runner_kind == "PRODUCT":
            # Bindings 2 and 3 for a PRODUCT Run: every Attempt, by the shared pure rules.
            self._validate_product_attempts(bundle, closure, invocation_history, stored=stored)
        else:
            self._validate_fixture_attempt(
                bundle, current_run, closure, invocation_history, stored=stored
            )

        # Binding 4: every Run artifact is declared by the Task.
        declared = {reference_key(reference) for reference in task_references(task)}
        for artifact in bundle.artifacts:
            artifact_key = (
                artifact.scope.project_id,
                artifact.scope.task_id,
                artifact.scope.run_id,
                artifact.artifact_id,
            )
            if artifact_key not in declared:
                _closure_failure(stored, "a pinned Run artifact is not declared by the Task")

        # Binding 5: the claimed evaluation is the bound, byte-verified report.
        evaluation = closure.evaluation
        if evaluation is None:
            return
        if task.runner_kind == "PRODUCT":
            self._validate_product_report(
                task, bundle, evaluation, review, content_store, stored=stored
            )
            return
        reference = evaluation.report_ref
        record = next(
            (
                item
                for item in bundle.artifacts
                if item.artifact_id == reference.artifact_id and item.scope == reference.scope
            ),
            None,
        )
        if record is None or record.content_sha256 != evaluation.report_sha256:
            _closure_failure(stored, "closure report is not in the pinned Run revision")
        if record.byte_count > _MAX_REPORT_BYTES:
            _closure_failure(stored, "closure report exceeds the 1 MiB report bound")
        try:
            content = read_verified_artifact(reference, self._execution_store, content_store)
        except ArtifactHistoryError as error:
            _closure_failure(stored, "closure report history does not resolve", cause=error)
        if hashlib.sha256(content).hexdigest() != evaluation.report_sha256:
            _closure_failure(stored, "closure report bytes do not match the claimed digest")
        try:
            report = decode_evaluation_report(content)
            input_digest = task_evaluation_input_sha256(task)
        except (TypeError, ValueError) as error:
            _closure_failure(stored, "closure report cannot be decoded", cause=error)
        if (report.project_id, report.task_id, report.snapshot_id) != (
            task.project_id,
            task.task_id,
            task.snapshot_id,
        ) or report.task_input_sha256 != input_digest:
            _closure_failure(stored, "closure report is not bound to this Task input")
        if report.plan_sha256 != evaluation.plan_sha256:
            _closure_failure(stored, "closure plan does not match the report", claim=True)
        if report.outcome != evaluation.outcome:
            _closure_failure(stored, "closure outcome does not match the report", claim=True)

    def _validate_fixture_attempt(
        self,
        bundle: ExecutionBundle,
        current_run: RunScope,
        closure: TaskClosureEvidence,
        invocation_history: ProviderInvocationHistory,
        *,
        stored: bool,
    ) -> None:
        # Binding 2: exactly one Step and one Attempt, in the state the closure implies.
        if len(bundle.steps) != 1 or len(bundle.attempts) != 1:
            _closure_failure(stored, "closure requires exactly one Step and one Attempt")
        step = bundle.steps[0]
        attempt = bundle.attempts[0]
        expected_outcome = RUN_STATE_ATTEMPT_OUTCOME[closure.run_state]
        attempt_id = closure.attempt_id
        fingerprint = closure.invocation_fingerprint
        if (
            attempt_id is None
            or fingerprint is None
            or attempt.attempt_id != attempt_id
            or attempt.step_id != step.step_id
            or step.state != closure.run_state
            or attempt.outcome != expected_outcome
        ):
            _closure_failure(stored, "pinned Step or Attempt does not match the closure")
        assert attempt_id is not None and fingerprint is not None

        # Binding 3: the retained provider outcome independently justifies the Attempt.
        invocation = invocation_history.get_invocation_for_attempt(current_run, attempt_id)
        if invocation is None:
            _closure_failure(stored, "closure Attempt has no retained invocation")
        try:
            valid_invocation = ProviderInvocationRecord.model_validate_json(
                invocation.model_dump_json()
            )
        except (AttributeError, ValidationError, ValueError, TypeError) as error:
            _closure_failure(stored, "retained invocation is invalid", cause=error)
        if (
            valid_invocation.plan.request.scope != current_run
            or valid_invocation.plan.request.attempt_id != attempt_id
            or valid_invocation.phase != "RECEIVED"
            or valid_invocation.receipt is None
            or valid_invocation.receipt.fingerprint != fingerprint
        ):
            _closure_failure(stored, "retained invocation does not match the closure")
        result = valid_invocation.receipt.response.exchange.result
        if (
            result is None
            or result.outcome != expected_outcome
            or result.process_terminated is not True
            or result.effects == "UNKNOWN"
            or attempt.finished_at != result.finished_at
            or attempt.started_at != result.started_at
        ):
            _closure_failure(stored, "retained invocation result does not match the Attempt")

    @staticmethod
    def _validate_product_attempts(
        bundle: ExecutionBundle,
        closure: TaskClosureEvidence,
        invocation_history: ProviderInvocationHistory,
        *,
        stored: bool,
    ) -> None:
        def lookup(scope: RunScope, attempt_id: str) -> ProviderInvocationRecord | None:
            invocation = invocation_history.get_invocation_for_attempt(scope, attempt_id)
            if invocation is None:
                return None
            try:
                return ProviderInvocationRecord.model_validate_json(invocation.model_dump_json())
            except (AttributeError, ValidationError, ValueError, TypeError) as error:
                _closure_failure(stored, "retained invocation is invalid", cause=error)

        try:
            derived = derive_product_attempt_evidence(
                bundle,
                lookup,
                getattr(invocation_history, "get_live_actions_for_attempt", None),
            )
        except ProductRunViolation as error:
            _closure_failure(stored, str(error), cause=error)
        if closure.product is None or closure.product.attempts != derived:
            _closure_failure(
                stored, "closure Attempt evidence does not match the pinned Run", claim=True
            )

    def _validate_product_report(
        self,
        task: TaskRecord,
        bundle: ExecutionBundle,
        evaluation: TaskClosureEvaluation,
        review: TaskReviewDecision | None,
        content_store: ArtifactContentStore,
        *,
        stored: bool,
    ) -> None:
        reference = evaluation.report_ref
        record = next(
            (
                item
                for item in bundle.artifacts
                if item.artifact_id == reference.artifact_id and item.scope == reference.scope
            ),
            None,
        )
        if record is None or record.content_sha256 != evaluation.report_sha256:
            _closure_failure(stored, "closure report is not in the pinned Run revision")
        if record.byte_count > _MAX_REPORT_BYTES:
            _closure_failure(stored, "closure report exceeds the 1 MiB report bound")
        try:
            content = read_verified_artifact(reference, self._execution_store, content_store)
        except ArtifactHistoryError as error:
            _closure_failure(stored, "closure report history does not resolve", cause=error)
        if hashlib.sha256(content).hexdigest() != evaluation.report_sha256:
            _closure_failure(stored, "closure report bytes do not match the claimed digest")
        try:
            report = decode_review_report(content)
            input_digest = product_task_input_sha256(task)
        except (TypeError, ValueError) as error:
            _closure_failure(stored, "closure report cannot be decoded", cause=error)
        if (report.project_id, report.task_id, report.snapshot_id) != (
            task.project_id,
            task.task_id,
            task.snapshot_id,
        ) or report.task_input_sha256 != input_digest:
            _closure_failure(stored, "closure report is not bound to this Task input")
        if report.plan_sha256 != evaluation.plan_sha256:
            _closure_failure(stored, "closure plan does not match the report", claim=True)
        if report.outcome != evaluation.outcome:
            _closure_failure(stored, "closure outcome does not match the report", claim=True)
        if review is None or (
            report.decision,
            report.actor_id,
            report.decided_at,
            report.result_artifact,
            report.result_artifact_sha256,
            report.head_commit_id,
        ) != (
            review.decision,
            review.actor_id,
            review.decided_at,
            review.result_artifact,
            review.result_artifact_sha256,
            review.head_commit_id,
        ):
            _closure_failure(
                stored, "closure report does not match the stored review decision", claim=True
            )
        try:
            result_bytes = read_verified_artifact(
                review.result_artifact, self._execution_store, content_store
            )
            change = decode_change_report(result_bytes)
        except (ArtifactHistoryError, TypeError, ValueError) as error:
            _closure_failure(
                stored, "the reviewed result is not a readable change report", cause=error
            )
        if change.head_commit_id != review.head_commit_id:
            _closure_failure(
                stored, "the review head commit differs from the result's head commit", claim=True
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
                        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                    )
                }
                tables = {name for kind, name in objects if kind == "table"}
                if app_id == _APPLICATION_ID and version == _FORMAT_VERSION:
                    self._validate_schema(connection, tables, objects, _FORMAT_VERSION)
                    connection.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                for table in ("metadata", "write_receipts", "task_heads"):
                    connection.execute(_DDL[table])
                _create_task_heads_v2_index(connection)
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
                    raise StorageCorruptionError("could not initialize Task database") from error
                raise

    @staticmethod
    def _validate_schema(
        connection: sqlite3.Connection,
        tables: set[str],
        objects: set[tuple[str, str]],
        format_version: int,
    ) -> None:
        if format_version == _FORMAT_VERSION_V1:
            ddl = _V1_DDL
            expected_objects = {("table", name) for name in _TABLES}
            expected_indexes: dict[str, str] = {}
        elif format_version == _FORMAT_VERSION:
            ddl = _DDL
            expected_objects = {("table", name) for name in _TABLES} | {
                ("index", name) for name in _INDEX_DDL
            }
            expected_indexes = _INDEX_DDL
        else:
            raise UnsupportedStorageFormat("Task database format version is unsupported")
        if tables != _TABLES or objects != expected_objects:
            raise UnsupportedStorageFormat("Task database schema has unexpected objects")
        for table, expected_ddl in ddl.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if (
                row is None
                or type(row[0]) is not str
                or " ".join(row[0].split()).upper() != expected_ddl.upper()
            ):
                raise UnsupportedStorageFormat("Task database table constraints are unsupported")
        for index, expected_ddl in expected_indexes.items():
            row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (index,)
            ).fetchone()
            if (
                row is None
                or type(row[0]) is not str
                or " ".join(row[0].split()).upper() != expected_ddl.upper()
            ):
                raise UnsupportedStorageFormat("Task database index is unsupported")
        metadata_summary = connection.execute(
            "SELECT typeof(key), length(CAST(key AS BLOB)), typeof(value), "
            "length(CAST(value AS BLOB)) FROM metadata ORDER BY key"
        ).fetchall()
        if len(metadata_summary) != 2 or any(
            row[0] != "text"
            or type(row[1]) is not int
            or row[1] < 0
            or row[1] > _MAX_METADATA_KEY_BYTES
            or row[2] != "text"
            or type(row[3]) is not int
            or row[3] < 0
            or row[3] > _MAX_METADATA_VALUE_BYTES
            for row in metadata_summary
        ):
            raise UnsupportedStorageFormat("Task database metadata exceeds the format bound")
        metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
        if metadata != {"format_id": _FORMAT_ID, "format_version": str(format_version)}:
            raise UnsupportedStorageFormat("Task database format metadata is unsupported")

    @contextmanager
    def _connection(
        self, *, validate: bool = True, existing_only: bool = False
    ) -> Iterator[sqlite3.Connection]:
        connection: sqlite3.Connection | None = None
        try:
            if existing_only:
                database = f"{self._path.as_uri()}?mode=rw"
                connection = sqlite3.connect(
                    database, timeout=self._timeout, isolation_level=None, uri=True
                )
            else:
                connection = sqlite3.connect(
                    self._path, timeout=self._timeout, isolation_level=None
                )
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate and (
                connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION
            ):
                raise UnsupportedStorageFormat("Task database format identity or version changed")
            yield connection
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("Task database operation failed") from error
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
            raise StorageUnavailable("Task database is busy or unavailable") from error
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
            raise StorageUnavailable("Task database is busy or unavailable") from error
        raise StorageCorruptionError("Task database operation failed") from error


def migrate_task_store_v1_to_v2(
    path: Path,
    configuration_store: ConfigurationStore,
    execution_store: ExecutionStore,
    *,
    invocation_history: ProviderInvocationHistory | None = None,
    content_store: ArtifactContentStore | None = None,
    timeout: float = 1.0,
) -> TaskStoreMigrationReceipt:
    """Explicitly migrate one closed, canonical v1 Task database to v2."""
    database_path = _validate_migration_path(path)
    validated_timeout = _validate_timeout(timeout)
    validator = object.__new__(SQLiteTaskStore)
    validator._path = database_path
    validator._timeout = validated_timeout
    validator._configuration_store = configuration_store
    validator._execution_store = execution_store
    validator._invocation_history = invocation_history
    validator._content_store = content_store

    with validator._connection(validate=False, existing_only=True) as connection:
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
            if app_id != _APPLICATION_ID or version != _FORMAT_VERSION_V1:
                raise UnsupportedStorageFormat("database is not the supported TaskStore v1 format")
            validator._validate_schema(connection, tables, objects, _FORMAT_VERSION_V1)
            _check_task_foreign_keys(connection)

            task_count = _read_count(connection, "SELECT COUNT(*) FROM task_heads")
            receipt_count = _read_count(connection, "SELECT COUNT(*) FROM write_receipts")
            connection.execute(
                "CREATE TEMP TABLE task_store_migration_scopes AS "
                "SELECT project_id, task_id FROM task_heads "
                "UNION SELECT project_id, task_id FROM write_receipts"
            )
            connection.execute(_V2_REPLACEMENT_DDL)
            migrated_task_count = 0
            scope_rows = connection.execute(
                "SELECT project_id, task_id FROM task_store_migration_scopes "
                "ORDER BY project_id, task_id"
            )
            for row in scope_rows:
                if type(row[0]) is not str or type(row[1]) is not str:
                    raise StorageCorruptionError("Task scope key is malformed")
                try:
                    key = TaskKey(project_id=row[0], task_id=row[1])
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError("Task scope key is malformed") from error
                head, _ = validator._load_scope(connection, key)
                if head is None:
                    raise StorageCorruptionError("Task receipt scope has no current head")

                created_at = head.stored.task.created_at
                revisions = connection.execute(
                    "SELECT request_json, receipt_json FROM write_receipts "
                    "WHERE project_id=? AND task_id=? ORDER BY storage_revision",
                    _key_tuple(key),
                )
                for payload in revisions:
                    if type(payload[0]) is not str or type(payload[1]) is not str:
                        raise StorageCorruptionError("stored Task receipt payload is malformed")
                    _, receipt = _decode_row((payload[0], payload[1]), key)
                    if receipt.stored.task.created_at != created_at:
                        raise StorageCorruptionError(
                            "Task creation time changed in retained history"
                        )

                connection.execute(
                    f"INSERT INTO {_V2_REPLACEMENT_TABLE}(project_id, task_id, "
                    "storage_revision, write_id, created_at_us) VALUES (?, ?, ?, ?, ?)",
                    (
                        *_key_tuple(key),
                        head.stored.storage_revision,
                        head.write_id,
                        _task_created_at_us(created_at),
                    ),
                )
                migrated_task_count += 1

            if migrated_task_count != task_count:
                raise StorageCorruptionError("Task migration scope count does not match its heads")
            if (
                _read_count(connection, f"SELECT COUNT(*) FROM {_V2_REPLACEMENT_TABLE}")
                != task_count
            ):
                raise StorageCorruptionError("Task replacement head count is inconsistent")

            connection.execute("DROP TABLE task_heads")
            _create_task_heads_v2_table(connection)
            connection.execute(
                "INSERT INTO task_heads(project_id, task_id, storage_revision, write_id, "
                "created_at_us) SELECT project_id, task_id, storage_revision, write_id, "
                f"created_at_us FROM {_V2_REPLACEMENT_TABLE}"
            )
            connection.execute(f"DROP TABLE {_V2_REPLACEMENT_TABLE}")
            _create_task_heads_v2_index(connection)
            _update_task_store_version(connection)

            migrated_objects = {
                (row[0], row[1])
                for row in connection.execute(
                    "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                )
            }
            migrated_tables = {name for kind, name in migrated_objects if kind == "table"}
            if (
                connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0] != _FORMAT_VERSION
            ):
                raise StorageCorruptionError("Task migration identity was not updated exactly")
            validator._validate_schema(
                connection, migrated_tables, migrated_objects, _FORMAT_VERSION
            )
            _check_task_foreign_keys(connection)
            if _read_count(connection, "SELECT COUNT(*) FROM task_heads") != task_count:
                raise StorageCorruptionError("Task migration head count changed")
            if _read_count(connection, "SELECT COUNT(*) FROM write_receipts") != receipt_count:
                raise StorageCorruptionError("Task migration receipt count changed")

            migrated_heads = connection.execute(
                "SELECT project_id, task_id, storage_revision, write_id, created_at_us "
                "FROM task_heads ORDER BY project_id, task_id"
            )
            for row in migrated_heads:
                if (
                    type(row[0]) is not str
                    or type(row[1]) is not str
                    or type(row[2]) is not int
                    or type(row[3]) is not str
                    or type(row[4]) is not int
                    or not _MIN_SIGNED_64 <= row[4] <= _MAX_SIGNED_64
                ):
                    raise StorageCorruptionError("migrated Task head is malformed")
                try:
                    key = TaskKey(project_id=row[0], task_id=row[1])
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError("migrated Task head is malformed") from error
                head, _ = validator._load_scope(connection, key)
                if (
                    head is None
                    or head.stored.storage_revision != row[2]
                    or head.write_id != row[3]
                    or _task_created_at_us(head.stored.task.created_at) != row[4]
                ):
                    raise StorageCorruptionError("migrated Task head does not match its history")

            connection.execute("DROP TABLE temp.task_store_migration_scopes")
            connection.commit()
        except sqlite3.OperationalError as error:
            if connection.in_transaction:
                connection.rollback()
            SQLiteTaskStore._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            if connection.in_transaction:
                connection.rollback()
            raise StorageCorruptionError("Task migration failed") from error
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise

    return TaskStoreMigrationReceipt(
        source_version=1,
        target_version=2,
        migrated_task_count=migrated_task_count,
        migrated_write_receipt_count=receipt_count,
    )


def _create_task_heads_v2_index(connection: sqlite3.Connection) -> None:
    connection.execute(_INDEX_DDL[_TASK_HEADS_V2_INDEX])


def _create_task_heads_v2_table(connection: sqlite3.Connection) -> None:
    connection.execute(_DDL["task_heads"])


def _update_task_store_version(connection: sqlite3.Connection) -> None:
    result = connection.execute(
        "UPDATE metadata SET value=? WHERE key='format_version'", (str(_FORMAT_VERSION),)
    )
    if result.rowcount != 1:
        raise StorageCorruptionError("Task migration metadata row is missing")
    connection.execute(f"PRAGMA user_version={_FORMAT_VERSION}")


def _check_task_foreign_keys(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise StorageCorruptionError("Task database contains a broken foreign key")


def _read_count(connection: sqlite3.Connection, statement: str) -> int:
    row = connection.execute(statement).fetchone()
    if row is None or type(row[0]) is not int or row[0] < 0:
        raise StorageCorruptionError("Task database count is malformed")
    return row[0]


def _validate_timeout(timeout: float) -> float:
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("timeout must be finite and between 0 and 30 seconds")
    return float(timeout)


def _validate_project_id(project_id: str) -> str:
    try:
        return _OPAQUE_ID_ADAPTER.validate_python(project_id)
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("project_id is invalid") from error


def _validate_migration_path(path: Path) -> Path:
    if not isinstance(path, Path):
        raise TypeError("path must be a pathlib.Path")
    if not path.is_absolute():
        raise ValueError("migration path must be absolute")
    try:
        details = path.lstat()
        resolved = path.resolve(strict=True)
    except FileNotFoundError as error:
        raise ValueError("migration database must already exist") from error
    except OSError as error:
        raise StorageUnavailable("Task database is busy or unavailable") from error
    if path != resolved or stat.S_ISLNK(details.st_mode) or not stat.S_ISREG(details.st_mode):
        raise ValueError("migration path must be a canonical regular database file")
    return resolved


def _closure_failure(
    stored: bool, message: str, *, claim: bool = False, cause: BaseException | None = None
) -> NoReturn:
    """Raise corruption for stored closure facts, else a reference or conflict error."""
    error: Exception
    if stored:
        error = StorageCorruptionError(message)
    elif claim:
        error = TaskStoreConflict(message)
    else:
        error = TaskReferenceError(message)
    if cause is not None:
        raise error from cause
    raise error


def _decode_row(row: tuple[object, ...], key: TaskKey) -> tuple[TaskWriteRequest, TaskWriteReceipt]:
    if type(row[0]) is not str or type(row[1]) is not str:
        raise StorageCorruptionError("stored Task receipt payload is malformed")
    try:
        request = TaskWriteRequest.model_validate_json(row[0])
        receipt = TaskWriteReceipt.model_validate_json(row[1])
        validate_task_write_receipt(request, receipt)
    except (ValidationError, ValueError, TypeError) as error:
        raise StorageCorruptionError("stored Task receipt is invalid") from error
    if (
        request.task.project_id != key.project_id
        or request.task.task_id != key.task_id
        or receipt.stored.task.project_id != key.project_id
        or receipt.stored.task.task_id != key.task_id
    ):
        raise StorageCorruptionError("stored Task scope does not match its key")
    return request, receipt


def _validate_key(key: TaskKey) -> TaskKey:
    if not isinstance(key, TaskKey):
        raise TypeError("key must be a TaskKey")
    try:
        return TaskKey.model_validate_json(key.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("Task key is invalid") from error


def _validate_request(request: TaskWriteRequest) -> TaskWriteRequest:
    if not isinstance(request, TaskWriteRequest):
        raise TypeError("request must be a TaskWriteRequest")
    try:
        valid = TaskWriteRequest.model_validate_json(request.model_dump_json())
        TaskRecord.model_validate_json(valid.task.model_dump_json())
        if valid.current_run is not None:
            type(valid.current_run).model_validate_json(valid.current_run.model_dump_json())
        validate_task_shape(
            valid.task,
            valid.current_run,
            initial=valid.expected_revision is None,
            closure=valid.closure,
            evaluation_plan_sha256=valid.evaluation_plan_sha256,
            review=valid.review,
        )
        validate_reference_categories(valid.task)
        return valid
    except (ValidationError, ValueError, TypeError) as error:
        if isinstance(error, TaskStoreConflict):
            raise
        raise ValueError("Task write request is invalid") from error


def _key_tuple(key: TaskKey) -> tuple[str, str]:
    return (key.project_id, key.task_id)


__all__ = ["SQLiteTaskStore", "migrate_task_store_v1_to_v2"]
