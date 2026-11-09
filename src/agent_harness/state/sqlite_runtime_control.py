"""Explicitly provisioned SQLite Runtime control journal."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import (
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.runtime_control import (
    MAX_CONTROL_CHAIN,
    MAX_CONTROL_PAYLOAD_BYTES,
    RuntimeControlCommandCursor,
    RuntimeControlCommandPage,
    RuntimeControlCommandRevision,
    RuntimeControlHead,
    RuntimeControlReceipt,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
    RuntimeEntityRevisionRef,
    validate_runtime_control_request,
)
from agent_harness.state.runtime_control_history import (
    RuntimeControlHistoryObservation,
    RuntimeControlOwnerRevision,
)

_APPLICATION_ID = 1096111179
_FORMAT_ID = "agent-harness-runtime-control"
_VERSION = 1
_SUPPORTED_MODES = ("EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH", "PRODUCT_DISPATCH")
_TABLES = {
    "metadata",
    "control_head",
    "owner_revisions",
    "owner_heads",
    "command_revisions",
    "command_heads",
    "write_receipts",
    "receipt_command_refs",
}
_INDEXES = {
    "command_revision_order": (
        "CREATE INDEX command_revision_order ON command_revisions(revision,command_id)"
    ),
    "owner_token_generation": (
        "CREATE INDEX owner_token_generation ON owner_revisions(owner_token,generation)"
    ),
}
_DDL = {
    "metadata": (
        "CREATE TABLE metadata (key TEXT PRIMARY KEY CHECK(length(CAST(key AS BLOB))<=64), "
        "value TEXT NOT NULL CHECK(length(CAST(value AS BLOB))<=128))"
    ),
    "control_head": (
        "CREATE TABLE control_head (singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
        "runtime_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=0), "
        "last_generation INTEGER NOT NULL CHECK(last_generation>=0), "
        "owner_generation INTEGER, owner_revision INTEGER, owner_json TEXT "
        "CHECK(owner_json IS NULL OR length(CAST(owner_json AS BLOB))<=65536), "
        "start_command_id TEXT, stop_command_id TEXT, recovery_only INTEGER NOT NULL "
        "CHECK(recovery_only IN (0,1)), "
        "FOREIGN KEY(owner_generation,owner_revision) "
        "REFERENCES owner_heads(generation,entity_revision) "
        "DEFERRABLE INITIALLY DEFERRED, "
        "FOREIGN KEY(start_command_id) REFERENCES command_heads(command_id) "
        "DEFERRABLE INITIALLY DEFERRED, "
        "FOREIGN KEY(stop_command_id) REFERENCES command_heads(command_id) "
        "DEFERRABLE INITIALLY DEFERRED)"
    ),
    "owner_revisions": (
        "CREATE TABLE owner_revisions (generation INTEGER NOT NULL, "
        "entity_revision INTEGER NOT NULL, "
        "revision INTEGER NOT NULL, owner_token TEXT NOT NULL, "
        "write_id TEXT NOT NULL, payload TEXT NOT NULL "
        "CHECK(length(CAST(payload AS BLOB))<=65536), "
        "PRIMARY KEY(generation,entity_revision), UNIQUE(generation,revision))"
    ),
    "owner_heads": (
        "CREATE TABLE owner_heads (generation INTEGER PRIMARY KEY, "
        "entity_revision INTEGER NOT NULL, "
        "UNIQUE(generation,entity_revision), "
        "FOREIGN KEY(generation,entity_revision) "
        "REFERENCES owner_revisions(generation,entity_revision))"
    ),
    "command_revisions": (
        "CREATE TABLE command_revisions (command_id TEXT NOT NULL, "
        "entity_revision INTEGER NOT NULL, "
        "revision INTEGER NOT NULL, "
        "write_id TEXT NOT NULL, payload TEXT NOT NULL "
        "CHECK(length(CAST(payload AS BLOB))<=65536), "
        "PRIMARY KEY(command_id,entity_revision), UNIQUE(command_id,revision))"
    ),
    "command_heads": (
        "CREATE TABLE command_heads (command_id TEXT PRIMARY KEY, "
        "entity_revision INTEGER NOT NULL, "
        "FOREIGN KEY(command_id,entity_revision) "
        "REFERENCES command_revisions(command_id,entity_revision))"
    ),
    "write_receipts": (
        "CREATE TABLE write_receipts (write_id TEXT PRIMARY KEY, revision INTEGER NOT NULL UNIQUE, "
        "request_json TEXT NOT NULL CHECK(length(CAST(request_json AS BLOB))<=65536), "
        "receipt_json TEXT NOT NULL CHECK(length(CAST(receipt_json AS BLOB))<=65536), "
        "owner_generation INTEGER, owner_revision INTEGER, "
        "original_command_id TEXT, original_command_revision INTEGER, "
        "decision_at TEXT NOT NULL CHECK(length(CAST(decision_at AS BLOB))<=64), "
        "FOREIGN KEY(owner_generation,owner_revision) "
        "REFERENCES owner_revisions(generation,entity_revision), "
        "FOREIGN KEY(original_command_id,original_command_revision) "
        "REFERENCES command_revisions(command_id,entity_revision))"
    ),
    "receipt_command_refs": (
        "CREATE TABLE receipt_command_refs (write_id TEXT NOT NULL, command_id TEXT NOT NULL, "
        "entity_revision INTEGER NOT NULL, PRIMARY KEY(write_id,command_id,entity_revision), "
        "FOREIGN KEY(write_id) REFERENCES write_receipts(write_id), "
        "FOREIGN KEY(command_id,entity_revision) "
        "REFERENCES command_revisions(command_id,entity_revision))"
    ),
}


class SQLiteRuntimeControlStore:
    """Persist one Runtime's control state at an explicit path."""

    def __init__(
        self,
        path: Path,
        runtime_id: str,
        *,
        mode: str = "EMPTY_OWNER_ONLY",
        existing_only: bool = False,
        timeout: float = 1.0,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if type(mode) is not str or mode not in _SUPPORTED_MODES:
            raise ValueError("mode must be EMPTY_OWNER_ONLY, FIXTURE_DISPATCH, or PRODUCT_DISPATCH")
        if not isinstance(path, Path):
            raise TypeError("path must be a pathlib.Path")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be finite and between 0 and 30 seconds")
        self._path = path
        self._mode = mode
        if type(existing_only) is not bool:
            raise TypeError("existing_only must be a bool")
        self._existing_only = existing_only
        try:
            RuntimeControlHead(runtime_id=runtime_id, revision=0, last_generation=0)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("runtime_id is invalid") from error
        self._runtime_id = runtime_id
        self._timeout = float(timeout)
        self._clock = clock
        self._initialize()

    @property
    def mode(self) -> str:
        return self._mode

    def get_history_at(
        self, revision: int, *, owner_generation: int, command_id: str
    ) -> RuntimeControlHistoryObservation | None:
        for value, label in (
            (revision, "revision"),
            (owner_generation, "owner_generation"),
        ):
            if type(value) is not int or not 1 <= value <= 2**63 - 1:
                raise ValueError(f"{label} must be a positive signed 64-bit integer")
        try:
            TypeAdapter(OpaqueId).validate_python(command_id)
        except (ValidationError, ValueError, TypeError) as error:
            raise ValueError("command_id is invalid") from error

        with self._connection(validate=False) as db:
            try:
                db.execute("BEGIN")
                self._validate_identity(db)
                receipt_metadata = db.execute(
                    "SELECT write_id,typeof(request_json),length(CAST(request_json AS BLOB)),"
                    "typeof(receipt_json),length(CAST(receipt_json AS BLOB)),"
                    "typeof(decision_at),length(CAST(decision_at AS BLOB)) "
                    "FROM write_receipts WHERE revision=?",
                    (revision,),
                ).fetchone()
                if receipt_metadata is None:
                    db.commit()
                    return None
                for type_index, size_index, kind in (
                    (1, 2, "request"),
                    (3, 4, "receipt"),
                    (5, 6, "decision time"),
                ):
                    self._check_payload_metadata(
                        receipt_metadata[type_index], receipt_metadata[size_index], kind
                    )
                receipt_row = db.execute(
                    "SELECT request_json,receipt_json,revision,owner_generation,owner_revision,"
                    "original_command_id,original_command_revision,decision_at "
                    "FROM write_receipts WHERE revision=?",
                    (revision,),
                ).fetchone()
                if receipt_row is None:
                    raise StorageCorruptionError("Runtime control receipt disappeared")
                write_id = receipt_metadata[0]
                receipt = self._validate_receipt_row(db, receipt_row, write_id)
                request = validate_runtime_control_request(json.loads(receipt_row[0]))
                if request.expected_revision + 1 != revision:
                    raise StorageCorruptionError(
                        "Runtime control receipt expected revision is inconsistent"
                    )

                owner = self._history_owner_at(db, owner_generation, revision)
                command = self._history_command_at(db, command_id, revision)
                try:
                    result = RuntimeControlHistoryObservation(
                        runtime_id=self._runtime_id,
                        revision=revision,
                        owner_generation=owner_generation,
                        command_id=command_id,
                        receipt=receipt,
                        owner=owner,
                        command=command,
                    )
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError(
                        "Runtime control history observation is malformed"
                    ) from error
                db.commit()
                return result
            except BaseException:
                if db.in_transaction:
                    db.rollback()
                raise

    def _history_owner_at(
        self, db: sqlite3.Connection, generation: int, cutoff: int
    ) -> RuntimeControlOwnerRevision | None:
        rows = db.execute(
            "SELECT entity_revision,revision,write_id,typeof(payload),"
            "length(CAST(payload AS BLOB)) FROM owner_revisions WHERE generation=? "
            "ORDER BY entity_revision LIMIT ?",
            (generation, MAX_CONTROL_CHAIN + 1),
        ).fetchall()
        if len(rows) > MAX_CONTROL_CHAIN:
            raise StorageCorruptionError("Runtime owner history exceeds its bound")
        self._load_owner_chain(db, generation)
        previous_global = 0
        selected: RuntimeControlOwnerRevision | None = None
        for row in rows:
            self._check_payload_metadata(row[3], row[4], "owner")
            if type(row[1]) is not int or row[1] <= previous_global:
                raise StorageCorruptionError("Runtime owner global revisions are inconsistent")
            previous_global = row[1]
            request = self._read_request_for_write(db, row[2], row[1])
            if request.expected_revision + 1 != row[1]:
                raise StorageCorruptionError("Runtime owner request revision is inconsistent")
            if row[1] <= cutoff:
                payload = db.execute(
                    "SELECT payload FROM owner_revisions WHERE generation=? AND entity_revision=?",
                    (generation, row[0]),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("Runtime owner revision disappeared")
                record = self._load_owner(payload[0])
                if record is None or record.identity.generation != generation:
                    raise StorageCorruptionError("Runtime owner index does not match its payload")
                try:
                    selected = RuntimeControlOwnerRevision(storage_revision=row[1], record=record)
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError(
                        "Runtime owner history observation is malformed"
                    ) from error
        return selected

    def _history_command_at(
        self, db: sqlite3.Connection, command_id: str, cutoff: int
    ) -> RuntimeControlCommandRevision | None:
        rows = db.execute(
            "SELECT entity_revision,revision,write_id,typeof(payload),"
            "length(CAST(payload AS BLOB)) FROM command_revisions WHERE command_id=? "
            "ORDER BY entity_revision LIMIT ?",
            (command_id, MAX_CONTROL_CHAIN + 1),
        ).fetchall()
        if len(rows) > MAX_CONTROL_CHAIN:
            raise StorageCorruptionError("Runtime command history exceeds its bound")
        self._load_command_chain(db, command_id)
        previous_global = 0
        selected: RuntimeControlCommandRevision | None = None
        for row in rows:
            self._check_payload_metadata(row[3], row[4], "command")
            if type(row[1]) is not int or row[1] <= previous_global:
                raise StorageCorruptionError("Runtime command global revisions are inconsistent")
            previous_global = row[1]
            request = self._read_request_for_write(db, row[2], row[1])
            if request.expected_revision + 1 != row[1]:
                raise StorageCorruptionError("Runtime command request revision is inconsistent")
            if row[1] <= cutoff:
                payload = db.execute(
                    "SELECT payload FROM command_revisions WHERE command_id=? "
                    "AND entity_revision=?",
                    (command_id, row[0]),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("Runtime command revision disappeared")
                record = self._parse_command(payload[0])
                if record.command.command_id != command_id:
                    raise StorageCorruptionError("Runtime command index does not match its payload")
                try:
                    selected = RuntimeControlCommandRevision(storage_revision=row[1], record=record)
                except (ValidationError, ValueError, TypeError) as error:
                    raise StorageCorruptionError(
                        "Runtime command history observation is malformed"
                    ) from error
        return selected

    def get_head(self) -> RuntimeControlHead:
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            owner_metadata = db.execute(
                "SELECT typeof(owner_json),length(CAST(owner_json AS BLOB)) "
                "FROM control_head WHERE singleton=1"
            ).fetchone()
            if owner_metadata is not None and owner_metadata[0] != "null":
                self._check_payload_metadata(owner_metadata[0], owner_metadata[1], "owner")
            row = db.execute("SELECT * FROM control_head WHERE singleton=1").fetchone()
            start_record = self._load_command_chain(db, row["start_command_id"]) if row else None
            stop_record = self._load_command_chain(db, row["stop_command_id"]) if row else None
            owner = self._load_owner(row["owner_json"]) if row else None
            if owner is not None and (
                owner.identity.runtime_id != self._runtime_id
                or owner.identity.generation != row["last_generation"]
            ):
                raise StorageCorruptionError(
                    "Runtime owner identity does not match the control head"
                )
            if owner is not None:
                historical_owner = self._load_owner_chain(db, owner.identity.generation)
                if historical_owner != owner:
                    raise StorageCorruptionError(
                        "Runtime owner history does not match the control head"
                    )
                if row["owner_generation"] != owner.identity.generation or row[
                    "owner_revision"
                ] != self._owner_revision(db, owner.identity.generation):
                    raise StorageCorruptionError("Runtime owner head reference is inconsistent")
            elif row["owner_generation"] is not None or row["owner_revision"] is not None:
                raise StorageCorruptionError("empty owner head has a dangling reference")
            if row and row["start_command_id"] is not None and start_record is None:
                raise StorageCorruptionError("active START command reference is missing")
            if row and row["stop_command_id"] is not None and stop_record is None:
                raise StorageCorruptionError("active STOP command reference is missing")
            if start_record is not None and (
                start_record.command.operation != "START"
                or start_record.outcome not in ("PENDING", "UNKNOWN")
            ):
                raise StorageCorruptionError("active START command is not eligible")
            if stop_record is not None and (
                stop_record.command.operation != "STOP"
                or stop_record.outcome not in ("PENDING", "UNKNOWN")
            ):
                raise StorageCorruptionError("active STOP command is not eligible")
            if stop_record is not None and (
                owner is None
                or not self._has_eligible_stop_proof(
                    db, stop_record.command.command_id, owner.identity
                )
            ):
                raise StorageCorruptionError("active STOP has no eligible BEGIN_STOP receipt")
            for command_id in (row["start_command_id"], row["stop_command_id"]):
                if command_id is not None:
                    head_revision = db.execute(
                        "SELECT entity_revision FROM command_heads WHERE command_id=?",
                        (command_id,),
                    ).fetchone()
                    if head_revision is None or head_revision[0] != self._command_revision(
                        db, command_id
                    ):
                        raise StorageCorruptionError(
                            "active command head reference is inconsistent"
                        )
            db.commit()
        if row is None:
            raise StorageCorruptionError("Runtime control head is missing")
        try:
            return RuntimeControlHead(
                runtime_id=row["runtime_id"],
                revision=row["revision"],
                last_generation=row["last_generation"],
                owner=owner,
                start_command=start_record,
                stop_command=stop_record,
                recovery_only=bool(row["recovery_only"]),
            )
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("Runtime control head is malformed") from error

    def get_command(self, command_id: str) -> RuntimeCommandRecord | None:
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            result = self._load_command_chain(db, command_id)
            db.commit()
        return result

    def get_command_revision(self, command_id: str, revision: int) -> RuntimeCommandRecord | None:
        self._validate_entity_revision(revision)
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            self._load_command_chain(db, command_id)
            row = db.execute(
                "SELECT typeof(payload),length(CAST(payload AS BLOB)) FROM command_revisions "
                "WHERE command_id=? AND entity_revision=?",
                (command_id, revision),
            ).fetchone()
            result = None
            if row is not None:
                self._check_payload_metadata(row[0], row[1], "command")
                payload = db.execute(
                    "SELECT payload FROM command_revisions WHERE command_id=? "
                    "AND entity_revision=?",
                    (command_id, revision),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("Runtime command revision disappeared")
                result = self._parse_command(payload[0])
            db.commit()
        return result

    def get_owner_revision(self, generation: int, revision: int) -> RuntimeOwnerRecord | None:
        self._validate_entity_revision(revision)
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            self._load_owner_chain(db, generation)
            row = db.execute(
                "SELECT typeof(payload),length(CAST(payload AS BLOB)) FROM owner_revisions "
                "WHERE generation=? AND entity_revision=?",
                (generation, revision),
            ).fetchone()
            result = None
            if row is not None:
                self._check_payload_metadata(row[0], row[1], "owner")
                payload = db.execute(
                    "SELECT payload FROM owner_revisions WHERE generation=? AND entity_revision=?",
                    (generation, revision),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("Runtime owner revision disappeared")
                result = self._load_owner(payload[0])
            db.commit()
        return result

    @staticmethod
    def _validate_entity_revision(revision: int) -> None:
        if type(revision) is not int or not 1 <= revision <= 2**63 - 1:
            raise ValueError("entity revision must be a positive signed 64-bit integer")

    def get_receipt(self, write_id: str) -> RuntimeControlReceipt | None:
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            metadata = db.execute(
                "SELECT typeof(request_json),length(CAST(request_json AS BLOB)),"
                "typeof(receipt_json),length(CAST(receipt_json AS BLOB)),"
                "typeof(decision_at),length(CAST(decision_at AS BLOB)) "
                "FROM write_receipts WHERE write_id=?",
                (write_id,),
            ).fetchone()
            if metadata is None:
                db.commit()
                return None
            self._check_payload_metadata(metadata[0], metadata[1], "request")
            self._check_payload_metadata(metadata[2], metadata[3], "receipt")
            self._check_payload_metadata(metadata[4], metadata[5], "decision time")
            row = db.execute(
                "SELECT request_json,receipt_json,revision,owner_generation,owner_revision,"
                "original_command_id,original_command_revision,decision_at "
                "FROM write_receipts WHERE write_id=?",
                (write_id,),
            ).fetchone()
            if row is None:
                raise StorageCorruptionError("Runtime control receipt disappeared")
            result = self._validate_receipt_row(db, row, write_id)
            db.commit()
            return result

    def _validate_receipt_row(
        self, db: sqlite3.Connection, row: sqlite3.Row, write_id: str
    ) -> RuntimeControlReceipt:
        try:
            if any(len(row[index].encode("utf-8")) > MAX_CONTROL_PAYLOAD_BYTES for index in (0, 1)):
                raise StorageCorruptionError(
                    "Runtime control receipt payload exceeds the storage bound"
                )
            request = validate_runtime_control_request(json.loads(row[0]))
            receipt = RuntimeControlReceipt.model_validate_json(row[1])
            if self._canonical(request) != row[0]:
                raise StorageCorruptionError("Runtime control request is not canonical")
            if request.write_id != write_id or request.runtime_id != self._runtime_id:
                raise StorageCorruptionError("Runtime control request identity is inconsistent")
            if receipt.write_id != write_id or receipt.runtime_id != request.runtime_id:
                raise StorageCorruptionError("Runtime control receipt identity is inconsistent")
            if receipt.operation != request.operation.operation:
                raise StorageCorruptionError("Runtime control receipt operation is inconsistent")
            if receipt.revision != row[2]:
                raise StorageCorruptionError("Runtime control receipt revision is inconsistent")
            try:
                decision_at = datetime.fromisoformat(row[7].replace("Z", "+00:00"))
            except (AttributeError, ValueError) as error:
                raise StorageCorruptionError("Runtime decision time is malformed") from error
            if decision_at.tzinfo is None or decision_at.astimezone(UTC) != receipt.committed_at:
                raise StorageCorruptionError("Runtime decision time disagrees with its receipt")
            owner_ref = receipt.owner_ref
            if owner_ref is None:
                if row[3] is not None or row[4] is not None:
                    raise StorageCorruptionError("unexpected Runtime owner reference columns")
            elif (
                row[3] is None
                or row[4] is None
                or owner_ref.entity_id != f"generation.{row[3]}"
                or owner_ref.revision != row[4]
            ):
                raise StorageCorruptionError("Runtime control owner reference is inconsistent")
            stored_refs = tuple(
                (ref[0], ref[1])
                for ref in db.execute(
                    "SELECT command_id,entity_revision FROM receipt_command_refs "
                    "WHERE write_id=? ORDER BY command_id,entity_revision",
                    (write_id,),
                ).fetchall()
            )
            expected_refs = tuple(
                sorted((ref.entity_id, ref.revision) for ref in receipt.command_refs)
            )
            if stored_refs != expected_refs:
                raise StorageCorruptionError("Runtime control command references are inconsistent")
            original = receipt.original_registration
            if original is None:
                if row[5] is not None or row[6] is not None:
                    raise StorageCorruptionError("unexpected original command reference columns")
            elif original.entity_id != row[5] or original.revision != row[6]:
                raise StorageCorruptionError(
                    "original command registration reference is inconsistent"
                )
            if receipt.result == "ALREADY_REGISTERED":
                if (
                    request.operation.operation != "REGISTER_COMMAND"
                    or original is None
                    or original.entity_id != request.operation.command.command_id
                    or original.revision != 1
                    or receipt.command_refs != (original,)
                ):
                    raise StorageCorruptionError("duplicate registration reference is invalid")
            elif receipt.result != "APPLIED" or original is not None:
                raise StorageCorruptionError("Runtime control receipt result is invalid")
            if owner_ref is not None:
                generation = int(owner_ref.entity_id.removeprefix("generation."))
                if self._load_owner_chain(db, generation) is None:
                    raise StorageCorruptionError("Runtime control owner history is missing")
                metadata = db.execute(
                    "SELECT typeof(payload),length(CAST(payload AS BLOB)),write_id,revision "
                    "FROM owner_revisions WHERE generation=? AND entity_revision=?",
                    (
                        int(owner_ref.entity_id.removeprefix("generation.")),
                        owner_ref.revision,
                    ),
                ).fetchone()
                if metadata is None:
                    raise StorageCorruptionError("Runtime control owner reference is dangling")
                self._check_payload_metadata(metadata[0], metadata[1], "owner")
                if receipt.result == "APPLIED" and (
                    metadata[2] != write_id or metadata[3] != receipt.revision
                ):
                    raise StorageCorruptionError(
                        "Runtime control owner reference has wrong provenance"
                    )
                payload = db.execute(
                    "SELECT payload FROM owner_revisions WHERE generation=? AND entity_revision=?",
                    (int(owner_ref.entity_id.removeprefix("generation.")), owner_ref.revision),
                ).fetchone()
                owner = None if payload is None else self._load_owner(payload[0])
                if owner is None or owner.identity.generation != int(
                    owner_ref.entity_id.removeprefix("generation.")
                ):
                    raise StorageCorruptionError("Runtime control owner reference is dangling")
            for ref in (*receipt.command_refs, original):
                if ref is None:
                    continue
                if self._load_command_chain(db, ref.entity_id) is None:
                    raise StorageCorruptionError("Runtime control command history is missing")
                metadata = db.execute(
                    "SELECT typeof(payload),length(CAST(payload AS BLOB)),write_id,revision "
                    "FROM command_revisions WHERE command_id=? AND entity_revision=?",
                    (ref.entity_id, ref.revision),
                ).fetchone()
                if metadata is None:
                    raise StorageCorruptionError("Runtime control command reference is dangling")
                self._check_payload_metadata(metadata[0], metadata[1], "command")
                if receipt.result == "APPLIED" and (
                    metadata[2] != write_id or metadata[3] != receipt.revision
                ):
                    raise StorageCorruptionError(
                        "Runtime control command reference has wrong provenance"
                    )
                if ref is original and metadata[0] == "text" and metadata[3] >= receipt.revision:
                    raise StorageCorruptionError(
                        "original registration is not an earlier command revision"
                    )
                payload = db.execute(
                    "SELECT payload FROM command_revisions WHERE command_id=? "
                    "AND entity_revision=?",
                    (ref.entity_id, ref.revision),
                ).fetchone()
                command = None if payload is None else self._parse_command(payload[0])
                if command is None or command.command.command_id != ref.entity_id:
                    raise StorageCorruptionError("Runtime control command reference is dangling")
                if ref is original:
                    creator = db.execute(
                        "SELECT revision,write_id FROM command_revisions "
                        "WHERE command_id=? AND entity_revision=?",
                        (ref.entity_id, ref.revision),
                    ).fetchone()
                    if creator is None or ref.revision != 1:
                        raise StorageCorruptionError("original command registration is invalid")
                    creator_request = self._read_request_for_write(db, creator[1], creator[0])
                    if (
                        creator_request.operation.operation != "REGISTER_COMMAND"
                        or creator_request.operation.command != command.command
                    ):
                        raise StorageCorruptionError(
                            "original command registration request is inconsistent"
                        )
            return receipt
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("Runtime control receipt is malformed") from error

    def list_commands(
        self, *, after: RuntimeControlCommandCursor | None = None, limit: int = 64
    ) -> RuntimeControlCommandPage:
        if type(limit) is not int or not 1 <= limit <= 128:
            raise ValueError("limit must be between 1 and 128")
        if after is None:
            cursor_revision, cursor_command_id = 0, ""
        else:
            cursor = RuntimeControlCommandCursor.model_validate(
                after.model_dump() if isinstance(after, RuntimeControlCommandCursor) else after
            )
            cursor_revision, cursor_command_id = cursor.storage_revision, cursor.command_id
        with self._connection() as db:
            db.execute("BEGIN")
            self._validate_identity(db)
            rows = db.execute(
                "SELECT revision,command_id,typeof(payload),length(CAST(payload AS BLOB)) "
                "FROM command_revisions WHERE revision>? "
                "OR (revision=? AND command_id COLLATE BINARY > ? COLLATE BINARY) "
                "ORDER BY revision ASC,command_id COLLATE BINARY ASC LIMIT ?",
                (cursor_revision, cursor_revision, cursor_command_id, limit + 1),
            ).fetchall()
            for row in rows:
                self._check_payload_metadata(row[2], row[3], "command")
            has_more = len(rows) > limit
            selected = rows[:limit]
            records: list[RuntimeControlCommandRevision] = []
            for revision, command_id, _, _ in selected:
                self._load_command_chain(db, command_id)
                payload = db.execute(
                    "SELECT payload FROM command_revisions WHERE command_id=? AND revision=?",
                    (command_id, revision),
                ).fetchone()
                if payload is None:
                    raise StorageCorruptionError("listed Runtime command disappeared")
                records.append(
                    RuntimeControlCommandRevision(
                        storage_revision=revision, record=self._parse_command(payload[0])
                    )
                )
            next_cursor = (
                RuntimeControlCommandCursor(
                    storage_revision=selected[-1][0], command_id=selected[-1][1]
                )
                if has_more and selected
                else None
            )
            db.commit()
        return RuntimeControlCommandPage(records=tuple(records), next_cursor=next_cursor)

    def apply(self, request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        valid = validate_runtime_control_request(request)
        request_json = self._canonical(valid)
        self._bound(request_json)
        with self._transaction() as db:
            existing_meta = db.execute(
                "SELECT typeof(request_json),length(CAST(request_json AS BLOB)),"
                "typeof(receipt_json),length(CAST(receipt_json AS BLOB)),"
                "typeof(decision_at),length(CAST(decision_at AS BLOB)) "
                "FROM write_receipts WHERE write_id=?",
                (valid.write_id,),
            ).fetchone()
            if existing_meta is not None:
                self._check_payload_metadata(existing_meta[0], existing_meta[1], "request")
                self._check_payload_metadata(existing_meta[2], existing_meta[3], "receipt")
                self._check_payload_metadata(existing_meta[4], existing_meta[5], "decision time")
            old = db.execute(
                "SELECT request_json,receipt_json,revision,owner_generation,owner_revision,"
                "original_command_id,original_command_revision,decision_at "
                "FROM write_receipts WHERE write_id=?",
                (valid.write_id,),
            ).fetchone()
            if old is not None:
                if old[0] != request_json:
                    raise RuntimeControlStoreConflict(
                        "write ID already contains a different request"
                    )
                return self._validate_receipt_row(db, old, valid.write_id)
            owner_metadata = db.execute(
                "SELECT typeof(owner_json),length(CAST(owner_json AS BLOB)) "
                "FROM control_head WHERE singleton=1"
            ).fetchone()
            if owner_metadata is not None and owner_metadata[0] != "null":
                self._check_payload_metadata(owner_metadata[0], owner_metadata[1], "owner")
            head = db.execute("SELECT * FROM control_head WHERE singleton=1").fetchone()
            if head is None or head["runtime_id"] != valid.runtime_id:
                raise RuntimeControlStoreConflict(
                    "Runtime identity does not match the owned journal"
                )
            if valid.expected_revision != head["revision"]:
                raise RuntimeControlStoreConflict("expected Runtime control revision is stale")
            now = self._clock()
            if now.tzinfo is None or now.utcoffset() is None:
                raise RuntimeControlStoreConflict("store clock must return an aware timestamp")
            now = now.astimezone(UTC)
            previous_metadata = db.execute(
                "SELECT typeof(decision_at),length(CAST(decision_at AS BLOB)) "
                "FROM write_receipts ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            if previous_metadata is not None:
                self._check_payload_metadata(
                    previous_metadata[0], previous_metadata[1], "decision time"
                )
            previous_time = db.execute(
                "SELECT decision_at FROM write_receipts ORDER BY revision DESC LIMIT 1"
            ).fetchone()
            if previous_time is not None:
                try:
                    last_decision = datetime.fromisoformat(previous_time[0].replace("Z", "+00:00"))
                except (AttributeError, ValueError) as error:
                    raise StorageCorruptionError(
                        "stored Runtime decision time is malformed"
                    ) from error
                if last_decision.tzinfo is None or now < last_decision:
                    raise RuntimeControlStoreConflict("store clock moved backward")
            if (
                valid.operation.operation == "REGISTER_COMMAND"
                and valid.operation.command.requested_at > now
            ):
                raise RuntimeControlStoreConflict("command request time is in the future")
            revision = head["revision"] + 1
            if revision > 2**63 - 1:
                raise StorageUnavailable("Runtime control revision capacity is exhausted")
            owner_json = head["owner_json"]
            start_id, stop_id = head["start_command_id"], head["stop_command_id"]
            recovery_only = bool(head["recovery_only"])
            command_record: RuntimeCommandRecord | None = None
            owner_record: RuntimeOwnerRecord | None = None
            original_registration: RuntimeEntityRevisionRef | None = None
            additional_command_ids: list[str] = []
            op = valid.operation
            result: Literal["APPLIED", "ALREADY_REGISTERED"] = "APPLIED"
            if op.operation == "REGISTER_COMMAND":
                if op.command.runtime_id != valid.runtime_id:
                    raise RuntimeControlStoreConflict("command belongs to another Runtime")
                if self._mode != "PRODUCT_DISPATCH" and op.command.execution_basis is not None:
                    raise RuntimeControlStoreConflict(
                        "Product execution basis is reserved for Product Runtime"
                    )
                command_record = RuntimeCommandRecord(command=op.command, outcome="PENDING")
                found = db.execute(
                    "SELECT entity_revision,write_id,payload FROM command_revisions "
                    "WHERE command_id=? ORDER BY entity_revision DESC LIMIT 1",
                    (op.command.command_id,),
                ).fetchone()
                if found is not None:
                    prior = self._parse_command(found[2])
                    if prior.command != op.command:
                        raise RuntimeControlStoreConflict(
                            "command ID already contains different command data"
                        )
                    result = "ALREADY_REGISTERED"
                    command_record = prior
                    original_row = db.execute(
                        "SELECT entity_revision,revision,write_id,payload FROM command_revisions "
                        "WHERE command_id=? ORDER BY entity_revision LIMIT 1",
                        (op.command.command_id,),
                    ).fetchone()
                    if original_row is None or original_row[0] != 1:
                        raise StorageCorruptionError("command registration history is missing")
                    original_record = self._parse_command(original_row[3])
                    original_request = self._read_request_for_write(
                        db, original_row[2], original_row[1]
                    )
                    if (
                        original_record.command != op.command
                        or original_request.operation.operation != "REGISTER_COMMAND"
                        or original_request.operation.command != op.command
                    ):
                        raise StorageCorruptionError(
                            "original command registration is inconsistent"
                        )
                    registration = db.execute(
                        "SELECT revision FROM write_receipts WHERE write_id=?", (original_row[2],)
                    ).fetchone()
                    if registration is None:
                        raise StorageCorruptionError("command registration receipt is missing")
                    original_registration = RuntimeEntityRevisionRef(
                        entity_kind="COMMAND",
                        entity_id=op.command.command_id,
                        revision=original_row[0],
                    )
                else:
                    result = "APPLIED"
                    if now >= op.command.deadline:
                        command_record = RuntimeCommandRecord(
                            command=op.command,
                            outcome="REJECTED",
                            acknowledged_at=now,
                            reason="command deadline expired before registration",
                        )
            elif op.operation == "CLAIM_START":
                if self._mode == "PRODUCT_DISPATCH":
                    if op.resource_digest is None:
                        raise RuntimeControlStoreConflict(
                            "Product START requires a fixed resource digest"
                        )
                    if op.execution_basis not in (
                        "FIXED_FAKE_V1",
                        "CODEX_PROCESS_BOUND_V1",
                        "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
                    ):
                        raise RuntimeControlStoreConflict(
                            "Product START requires a supported execution basis"
                        )
                    if (
                        op.execution_basis
                        in (
                            "CODEX_PROCESS_BOUND_V1",
                            "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
                        )
                        and op.provider_recovery_capsule_digest is None
                    ):
                        raise RuntimeControlStoreConflict(
                            f"{op.execution_basis} requires a recovery capsule digest"
                        )
                elif op.resource_digest is not None:
                    raise RuntimeControlStoreConflict(
                        "fixed resource digest is reserved for Product Runtime"
                    )
                if self._mode != "PRODUCT_DISPATCH" and (
                    op.provider_recovery_capsule_digest is not None
                    or op.execution_basis is not None
                ):
                    raise RuntimeControlStoreConflict(
                        "Product execution provenance is reserved for Product Runtime"
                    )
                command_record = self._required_command(db, op.command_id)
                owner_record = self._load_owner(owner_json)
                self._require_pending(command_record, "START", now)
                if self._mode == "PRODUCT_DISPATCH":
                    if (
                        command_record.command.execution_basis is None
                        or command_record.command.execution_basis != op.execution_basis
                    ):
                        raise RuntimeControlStoreConflict(
                            "Product START execution basis does not match its command"
                        )
                elif command_record.command.execution_basis is not None:
                    raise RuntimeControlStoreConflict(
                        "Product execution basis is reserved for Product Runtime"
                    )
                if start_id is not None or stop_id is not None:
                    raise RuntimeControlStoreConflict(
                        "Runtime has an active command or recovery fence"
                    )
                if op.owner_identity.runtime_id != valid.runtime_id:
                    raise RuntimeControlStoreConflict("owner identity belongs to another Runtime")
                if op.owner_identity.generation != command_record.command.target_generation + 1:
                    raise RuntimeControlStoreConflict(
                        "owner generation does not match START target"
                    )
                if op.owner_identity.generation != head["last_generation"] + 1:
                    raise RuntimeControlStoreConflict(
                        "START target is not the last allocated generation"
                    )
                if owner_record is not None and owner_record.state not in ("STOPPED", "FAILED"):
                    raise RuntimeControlStoreConflict("previous owner generation is not terminal")
                if recovery_only and (
                    owner_record is None or owner_record.state not in ("STOPPED", "FAILED")
                ):
                    raise RuntimeControlStoreConflict(
                        "recovery fence requires terminal reconciliation"
                    )
                if recovery_only and self._mode == "PRODUCT_DISPATCH":
                    if (
                        owner_record is None
                        or owner_record.resource_digest is None
                        or owner_record.resource_digest != op.resource_digest
                    ):
                        raise RuntimeControlStoreConflict(
                            "fixed resource digest does not match the recovery fence"
                        )
                if op.owner_identity.generation > 2**63 - 1:
                    raise StorageUnavailable("Runtime generation capacity is exhausted")
                reused_token = db.execute(
                    "SELECT generation FROM owner_revisions WHERE owner_token=? "
                    "AND generation<>? LIMIT 1",
                    (op.owner_identity.owner_token, op.owner_identity.generation),
                ).fetchone()
                if reused_token is not None:
                    raise RuntimeControlStoreConflict(
                        "owner token was already used by another generation"
                    )
                owner_record = RuntimeOwnerRecord(
                    identity=op.owner_identity,
                    process=op.process_identity,
                    state="STARTING",
                    created_at=now,
                    updated_at=now,
                    resource_digest=op.resource_digest,
                    provider_recovery_capsule_digest=op.provider_recovery_capsule_digest,
                    execution_basis=op.execution_basis,
                )
                owner_json = owner_record.model_dump_json()
                start_id = op.command_id
                recovery_only = False
                command_record = self._required_command(db, op.command_id)
            elif op.operation == "READY":
                command_record = self._bound_command(db, op.command_id, start_id, "START")
                owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                self._require_pending(command_record, "START", now)
                if owner_record.state != "STARTING":
                    raise RuntimeControlStoreConflict("owner is not starting")
                owner_record = owner_record.model_copy(
                    update={"state": "RUNNING", "updated_at": now}
                )
                command_record = RuntimeCommandRecord(
                    command=command_record.command,
                    outcome="SUCCEEDED",
                    acknowledged_by=op.owner_identity,
                    runtime_state="RUNNING",
                    acknowledged_at=now,
                )
                owner_json, start_id = owner_record.model_dump_json(), None
            elif op.operation == "FAIL_START":
                command_record = self._bound_command(db, op.command_id, start_id, "START")
                owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                self._require_pending(command_record, "START")
                if owner_record.state != "STARTING":
                    raise RuntimeControlStoreConflict("only a STARTING owner can fail startup")
                owner_record = owner_record.model_copy(
                    update={
                        "state": "FAILED",
                        "updated_at": now,
                        "finished_at": now,
                        "reason": op.reason,
                    }
                )
                command_record = RuntimeCommandRecord(
                    command=command_record.command,
                    outcome="FAILED",
                    acknowledged_by=op.owner_identity,
                    runtime_state="FAILED",
                    acknowledged_at=now,
                    reason=op.reason,
                )
                owner_json, start_id = owner_record.model_dump_json(), None
            elif op.operation == "BEGIN_STOP":
                command_record = self._required_command(db, op.command_id)
                owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                self._require_pending(command_record, "STOP", now)
                if command_record.command.target_generation != op.owner_identity.generation:
                    raise RuntimeControlStoreConflict(
                        "STOP target does not match current generation"
                    )
                if stop_id is not None:
                    raise RuntimeControlStoreConflict("another STOP command is already bound")
                if owner_record.state not in ("RUNNING", "STARTING"):
                    raise RuntimeControlStoreConflict("owner state does not permit STOP")
                if start_id is not None:
                    start = self._required_command(db, start_id)
                    if start.outcome != "PENDING":
                        raise StorageCorruptionError("active START binding is not pending")
                    start_record = RuntimeCommandRecord(
                        command=start.command,
                        outcome="FAILED",
                        acknowledged_by=op.owner_identity,
                        runtime_state="STOPPING",
                        acknowledged_at=now,
                        reason="startup interrupted by STOP",
                    )
                    self._insert_command(db, start_id, revision, valid.write_id, start_record)
                    additional_command_ids.append(start_id)
                    start_id = None
                owner_record = owner_record.model_copy(
                    update={"state": "STOPPING", "updated_at": now}
                )
                owner_json, stop_id = owner_record.model_dump_json(), op.command_id
            elif op.operation == "CONFIRM_STOP":
                command_record = self._bound_command(db, op.command_id, stop_id, "STOP")
                owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                if command_record.outcome not in ("PENDING", "UNKNOWN"):
                    raise RuntimeControlStoreConflict("STOP command is already resolved")
                if owner_record.state not in ("STOPPING", "RECOVERY_REQUIRED"):
                    raise RuntimeControlStoreConflict(
                        "owner state does not permit STOP confirmation"
                    )
                if recovery_only:
                    raise RuntimeControlStoreConflict(
                        "abandoned recovery cannot acknowledge old-owner STOP"
                    )
                if not self._has_eligible_stop_proof(db, op.command_id, op.owner_identity):
                    raise RuntimeControlStoreConflict(
                        "STOP confirmation lacks its original eligible BEGIN_STOP receipt"
                    )
                owner_record = owner_record.model_copy(
                    update={
                        "state": "STOPPED",
                        "updated_at": now,
                        "finished_at": now,
                        "reason": None,
                    }
                )
                command_record = RuntimeCommandRecord(
                    command=command_record.command,
                    outcome="SUCCEEDED",
                    acknowledged_by=op.owner_identity,
                    runtime_state="STOPPED",
                    acknowledged_at=now,
                )
                owner_json, stop_id = owner_record.model_dump_json(), None
            elif op.operation == "REQUIRE_RECOVERY":
                owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                if owner_record.state not in (
                    "STARTING",
                    "RUNNING",
                    "STOPPING",
                    "RECOVERY_REQUIRED",
                ):
                    raise RuntimeControlStoreConflict("owner state does not permit recovery")
                owner_record = owner_record.model_copy(
                    update={"state": "RECOVERY_REQUIRED", "updated_at": now, "reason": op.reason}
                )
                owner_json = owner_record.model_dump_json()
                active_id = start_id or stop_id
                if active_id is not None:
                    previous = self._required_command(db, active_id)
                    if previous.outcome == "PENDING":
                        command_record = RuntimeCommandRecord(
                            command=previous.command,
                            outcome="UNKNOWN",
                            acknowledged_at=now,
                            acknowledged_by=op.owner_identity,
                            runtime_state="RECOVERY_REQUIRED",
                            reason=op.reason,
                        )
                    else:
                        command_record = previous
            elif op.operation == "REJECT_COMMAND":
                command_record = self._required_command(db, op.command_id)
                if command_record.outcome != "PENDING" or op.command_id in (start_id, stop_id):
                    raise RuntimeControlStoreConflict(
                        "only an unbound pending command can be rejected"
                    )
                command_record = RuntimeCommandRecord(
                    command=command_record.command,
                    outcome="REJECTED",
                    acknowledged_at=now,
                    reason=op.reason,
                )
            elif op.operation == "EXPIRE_COMMAND":
                command_record = self._required_command(db, op.command_id)
                if command_record.outcome != "PENDING" or now < command_record.command.deadline:
                    raise RuntimeControlStoreConflict("command is not an expired pending command")
                if op.command_id in (start_id, stop_id):
                    if op.owner_identity is None:
                        raise RuntimeControlStoreConflict(
                            "bound expiry requires current owner identity"
                        )
                    owner_record = self._check_owner(owner_json, op.owner_identity, recovery_only)
                    owner_record = owner_record.model_copy(
                        update={
                            "state": "RECOVERY_REQUIRED",
                            "updated_at": now,
                            "reason": "command expired",
                        }
                    )
                    owner_json = owner_record.model_dump_json()
                    command_record = RuntimeCommandRecord(
                        command=command_record.command,
                        outcome="UNKNOWN",
                        acknowledged_at=now,
                        acknowledged_by=op.owner_identity,
                        runtime_state="RECOVERY_REQUIRED",
                        reason="command expired while bound",
                    )
                else:
                    command_record = RuntimeCommandRecord(
                        command=command_record.command,
                        outcome="REJECTED",
                        acknowledged_at=now,
                        reason="command deadline expired",
                    )
            elif op.operation == "RECOVER_ABANDONED":
                owner_record = self._load_owner(owner_json)
                if self._mode == "PRODUCT_DISPATCH":
                    if (
                        op.resource_digest is None
                        or owner_record is None
                        or owner_record.resource_digest is None
                        or owner_record.resource_digest != op.resource_digest
                    ):
                        raise RuntimeControlStoreConflict(
                            "fixed resource digest does not match the abandoned owner"
                        )
                elif op.resource_digest is not None:
                    raise RuntimeControlStoreConflict(
                        "fixed resource digest is reserved for Product Runtime"
                    )
                if self._mode == "PRODUCT_DISPATCH":
                    retained_capsule_digest = (
                        None
                        if owner_record is None
                        else owner_record.provider_recovery_capsule_digest
                    )
                    if retained_capsule_digest != op.provider_recovery_capsule_digest:
                        raise RuntimeControlStoreConflict(
                            "provider recovery capsule digest does not match the abandoned owner"
                        )
                    if (
                        owner_record is None
                        or owner_record.execution_basis is None
                        or owner_record.execution_basis != op.execution_basis
                    ):
                        raise RuntimeControlStoreConflict(
                            "execution basis does not match the abandoned Product owner"
                        )
                elif (
                    op.provider_recovery_capsule_digest is not None
                    or op.execution_basis is not None
                ):
                    raise RuntimeControlStoreConflict(
                        "Product execution provenance is reserved for Product Runtime"
                    )
                if owner_record is None or owner_record.identity != op.expected_owner_identity:
                    raise RuntimeControlStoreConflict("abandoned owner identity is stale")
                if owner_record.process == op.observer_process:
                    raise RuntimeControlStoreConflict(
                        "recovery observer must differ from retained owner"
                    )
                if recovery_only and owner_record.state not in ("RECOVERY_REQUIRED",):
                    raise RuntimeControlStoreConflict("terminal abandoned generation is sealed")
                if owner_record.state not in (
                    "STARTING",
                    "RUNNING",
                    "STOPPING",
                    "RECOVERY_REQUIRED",
                ):
                    raise RuntimeControlStoreConflict(
                        "owner state does not permit abandoned recovery"
                    )
                if op.state in ("STOPPED", "FAILED"):
                    owner_record = owner_record.model_copy(
                        update={
                            "state": op.state,
                            "updated_at": now,
                            "finished_at": now,
                            "reason": op.reason,
                        }
                    )
                    start_id = stop_id = None
                else:
                    owner_record = owner_record.model_copy(
                        update={
                            "state": "RECOVERY_REQUIRED",
                            "updated_at": now,
                            "reason": op.reason,
                        }
                    )
                owner_json, recovery_only = owner_record.model_dump_json(), True
                active_id = head["start_command_id"] or head["stop_command_id"]
                if active_id is not None:
                    prior = self._required_command(db, active_id)
                    if prior.outcome in ("PENDING", "UNKNOWN"):
                        command_record = RuntimeCommandRecord(
                            command=prior.command,
                            outcome="UNKNOWN",
                            acknowledged_at=now,
                            reason=op.reason,
                        )
                    else:
                        command_record = prior
            else:
                raise RuntimeControlStoreConflict("unknown Runtime control operation")
            if result == "ALREADY_REGISTERED":
                if original_registration is None:
                    raise StorageCorruptionError("duplicate registration reference is missing")
                command_ref_revision = original_registration.revision
            elif command_record is not None:
                command_ref_revision = (
                    self._command_revision(db, command_record.command.command_id) + 1
                )
            else:
                command_ref_revision = 0
            receipt = RuntimeControlReceipt(
                write_id=valid.write_id,
                runtime_id=valid.runtime_id,
                revision=revision,
                operation=op.operation,
                result=result,
                committed_at=now,
                owner_ref=(
                    RuntimeEntityRevisionRef(
                        entity_kind="OWNER",
                        entity_id=f"generation.{owner_record.identity.generation}",
                        revision=self._owner_revision(db, owner_record.identity.generation) + 1,
                    )
                    if owner_json != head["owner_json"] and owner_record is not None
                    else None
                ),
                command_refs=(
                    tuple(
                        [
                            RuntimeEntityRevisionRef(
                                entity_kind="COMMAND",
                                entity_id=command_record.command.command_id,
                                revision=command_ref_revision,
                            )
                        ]
                    )
                    if command_record is not None
                    else ()
                )
                + tuple(
                    RuntimeEntityRevisionRef(
                        entity_kind="COMMAND",
                        entity_id=command_id,
                        revision=self._command_revision(db, command_id),
                    )
                    for command_id in additional_command_ids
                ),
                original_registration=original_registration,
            )
            receipt_json = self._canonical(receipt)
            self._bound(receipt_json)
            if result == "APPLIED" and command_record is not None:
                self._insert_command(
                    db, command_record.command.command_id, revision, valid.write_id, command_record
                )
            if owner_json != head["owner_json"]:
                owner_record = self._load_owner(owner_json)
                if owner_record is None:
                    raise StorageCorruptionError("owner transition removed the owner record")
                count = db.execute(
                    "SELECT COUNT(*) FROM owner_revisions WHERE generation=?",
                    (owner_record.identity.generation,),
                ).fetchone()[0]
                if count >= 32:
                    raise StorageUnavailable("Runtime owner revision capacity is exhausted")
                entity_revision = count + 1
                payload = owner_record.model_dump_json()
                self._bound(payload)
                db.execute(
                    "INSERT INTO owner_revisions VALUES (?,?,?,?,?,?)",
                    (
                        owner_record.identity.generation,
                        entity_revision,
                        revision,
                        owner_record.identity.owner_token,
                        valid.write_id,
                        payload,
                    ),
                )
                db.execute(
                    "INSERT INTO owner_heads VALUES (?,?) ON CONFLICT(generation) "
                    "DO UPDATE SET entity_revision=excluded.entity_revision",
                    (owner_record.identity.generation, entity_revision),
                )
            owner_ref = receipt.owner_ref
            original_ref = receipt.original_registration
            db.execute(
                "INSERT INTO write_receipts VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    valid.write_id,
                    revision,
                    request_json,
                    receipt_json,
                    int(owner_ref.entity_id.removeprefix("generation.")) if owner_ref else None,
                    owner_ref.revision if owner_ref else None,
                    original_ref.entity_id if original_ref else None,
                    original_ref.revision if original_ref else None,
                    now.isoformat().replace("+00:00", "Z"),
                ),
            )
            db.executemany(
                "INSERT INTO receipt_command_refs VALUES (?,?,?)",
                ((valid.write_id, ref.entity_id, ref.revision) for ref in receipt.command_refs),
            )
            db.execute(
                "UPDATE control_head SET revision=?,owner_json=?,start_command_id=?,"
                "stop_command_id=?,recovery_only=?,last_generation=?,owner_generation=?,"
                "owner_revision=? WHERE singleton=1",
                (
                    revision,
                    owner_json,
                    start_id,
                    stop_id,
                    int(recovery_only),
                    max(head["last_generation"], owner_record.identity.generation)
                    if owner_record is not None
                    else head["last_generation"],
                    owner_record.identity.generation
                    if owner_record is not None
                    else head["owner_generation"],
                    receipt.owner_ref.revision
                    if receipt.owner_ref is not None
                    else head["owner_revision"],
                ),
            )
            return receipt

    def _insert_command(
        self,
        db: sqlite3.Connection,
        command_id: str,
        revision: int,
        write_id: str,
        record: RuntimeCommandRecord,
    ) -> None:
        count = db.execute(
            "SELECT COUNT(*) FROM command_revisions WHERE command_id=?", (command_id,)
        ).fetchone()[0]
        if count >= 32:
            raise StorageUnavailable("Runtime command revision capacity is exhausted")
        entity_revision = count + 1
        try:
            record = RuntimeCommandRecord.model_validate(record.model_dump())
        except (ValidationError, ValueError, TypeError) as error:
            raise RuntimeControlStoreConflict("command record failed validation") from error
        payload = self._canonical(record)
        self._bound(payload)
        db.execute(
            "INSERT INTO command_revisions VALUES (?,?,?,?,?)",
            (command_id, entity_revision, revision, write_id, payload),
        )
        db.execute(
            "INSERT INTO command_heads VALUES (?,?) ON CONFLICT(command_id) "
            "DO UPDATE SET entity_revision=excluded.entity_revision",
            (command_id, entity_revision),
        )

    def _required_command(self, db: sqlite3.Connection, command_id: str) -> RuntimeCommandRecord:
        record = self._load_command_chain(db, command_id)
        if record is None:
            raise RuntimeControlStoreConflict("command does not exist")
        return record

    def _load_command_chain(
        self, db: sqlite3.Connection, command_id: str
    ) -> RuntimeCommandRecord | None:
        rows = db.execute(
            "SELECT entity_revision,revision,write_id,typeof(payload),"
            "length(CAST(payload AS BLOB)) "
            "FROM command_revisions "
            "WHERE command_id=? ORDER BY entity_revision LIMIT 33",
            (command_id,),
        ).fetchall()
        if len(rows) > 32:
            raise StorageCorruptionError("Runtime command history exceeds its bound")
        current = None
        identity = None
        entity_revision = 0
        for row in rows:
            self._check_payload_metadata(row[3], row[4], "command")
            payload = db.execute(
                "SELECT payload FROM command_revisions WHERE command_id=? AND entity_revision=?",
                (command_id, row[0]),
            ).fetchone()
            if payload is None:
                raise StorageCorruptionError("Runtime command revision disappeared")
            if row[0] != entity_revision + 1:
                raise StorageCorruptionError("Runtime command history has a missing revision")
            entity_revision = row[0]
            record = self._parse_command(payload[0])
            if record.command.command_id != command_id:
                raise StorageCorruptionError("Runtime command index does not match its payload")
            if identity is not None and record.command != identity:
                raise StorageCorruptionError("Runtime command identity changed across revisions")
            identity = record.command
            receipt = db.execute(
                "SELECT revision FROM write_receipts WHERE write_id=?", (row[2],)
            ).fetchone()
            if receipt is None or receipt[0] != row[1]:
                raise StorageCorruptionError("Runtime command revision receipt is missing")
            request = self._read_request_for_write(db, row[2], row[1])
            decision_time = self._decision_time_for_write(db, row[2], row[1])
            expected = self._derive_command_revision(request, current, decision_time, command_id)
            if expected is None or expected != record:
                raise StorageCorruptionError(
                    "Runtime command revision does not match its semantic request"
                )
            current = record
        stored_head = db.execute(
            "SELECT entity_revision FROM command_heads WHERE command_id=?", (command_id,)
        ).fetchone()
        if (current is None) != (stored_head is None) or (
            current is not None and stored_head[0] != entity_revision
        ):
            raise StorageCorruptionError("Runtime command head reference is inconsistent")
        return current

    def _load_owner_chain(
        self, db: sqlite3.Connection, generation: int
    ) -> RuntimeOwnerRecord | None:
        rows = db.execute(
            "SELECT entity_revision,revision,owner_token,write_id,typeof(payload),"
            "length(CAST(payload AS BLOB)) "
            "FROM owner_revisions "
            "WHERE generation=? ORDER BY entity_revision LIMIT 33",
            (generation,),
        ).fetchall()
        if len(rows) > 32:
            raise StorageCorruptionError("Runtime owner history exceeds its bound")
        current = None
        identity = None
        process = None
        entity_revision = 0
        for row in rows:
            self._check_payload_metadata(row[4], row[5], "owner")
            payload = db.execute(
                "SELECT payload FROM owner_revisions WHERE generation=? AND entity_revision=?",
                (generation, row[0]),
            ).fetchone()
            if payload is None:
                raise StorageCorruptionError("Runtime owner revision disappeared")
            if row[0] != entity_revision + 1:
                raise StorageCorruptionError("Runtime owner history has a missing revision")
            entity_revision = row[0]
            record = self._load_owner(payload[0])
            if record is None or record.identity.generation != generation:
                raise StorageCorruptionError("Runtime owner index does not match its payload")
            if record.identity.owner_token != row[2]:
                raise StorageCorruptionError("Runtime owner token index does not match its payload")
            if identity is not None and record.identity != identity:
                raise StorageCorruptionError("Runtime owner identity changed across revisions")
            if process is not None and record.process != process:
                raise StorageCorruptionError(
                    "Runtime owner process identity changed across revisions"
                )
            identity = record.identity
            process = record.process
            receipt = db.execute(
                "SELECT revision FROM write_receipts WHERE write_id=?", (row[3],)
            ).fetchone()
            if receipt is None or receipt[0] != row[1]:
                raise StorageCorruptionError("Runtime owner revision receipt is missing")
            request = self._read_request_for_write(db, row[3], row[1])
            decision_time = self._decision_time_for_write(db, row[3], row[1])
            expected = self._derive_owner_revision(request, current, decision_time, generation)
            if expected is None or expected != record:
                raise StorageCorruptionError(
                    "Runtime owner revision does not match its semantic request"
                )
            current = record
        stored_head = db.execute(
            "SELECT entity_revision FROM owner_heads WHERE generation=?", (generation,)
        ).fetchone()
        if (current is None) != (stored_head is None) or (
            current is not None and stored_head[0] != entity_revision
        ):
            raise StorageCorruptionError("Runtime owner head reference is inconsistent")
        return current

    @staticmethod
    def _command_revision(db: sqlite3.Connection, command_id: str) -> int:
        row = db.execute(
            "SELECT entity_revision FROM command_revisions WHERE command_id=? "
            "ORDER BY entity_revision DESC LIMIT 1",
            (command_id,),
        ).fetchone()
        if row is None:
            return 0
        return int(row[0])

    @staticmethod
    def _owner_revision(db: sqlite3.Connection, generation: int) -> int:
        row = db.execute(
            "SELECT entity_revision FROM owner_revisions WHERE generation=? "
            "ORDER BY entity_revision DESC LIMIT 1",
            (generation,),
        ).fetchone()
        if row is None:
            return 0
        return int(row[0])

    def _read_request_for_write(
        self, db: sqlite3.Connection, write_id: str, storage_revision: int
    ) -> RuntimeControlWriteRequest:
        metadata = db.execute(
            "SELECT typeof(request_json),length(CAST(request_json AS BLOB)) "
            "FROM write_receipts WHERE write_id=? AND revision=?",
            (write_id, storage_revision),
        ).fetchone()
        if metadata is None:
            raise StorageCorruptionError("entity revision has no matching write receipt")
        self._check_payload_metadata(metadata[0], metadata[1], "request")
        row = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id=? AND revision=?",
            (write_id, storage_revision),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("entity revision request disappeared")
        try:
            request = validate_runtime_control_request(json.loads(row[0]))
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("entity revision request is malformed") from error
        if request.write_id != write_id or request.runtime_id != self._runtime_id:
            raise StorageCorruptionError("entity revision request identity is inconsistent")
        if self._canonical(request) != row[0]:
            raise StorageCorruptionError("entity revision request is not canonical")
        return request

    @staticmethod
    def _decision_time_for_write(
        db: sqlite3.Connection, write_id: str, storage_revision: int
    ) -> datetime:
        row = db.execute(
            "SELECT decision_at FROM write_receipts WHERE write_id=? AND revision=?",
            (write_id, storage_revision),
        ).fetchone()
        if row is None:
            raise StorageCorruptionError("entity revision decision time is missing")
        try:
            decision = datetime.fromisoformat(row[0].replace("Z", "+00:00"))
        except (AttributeError, ValueError) as error:
            raise StorageCorruptionError("entity revision decision time is malformed") from error
        if decision.tzinfo is None:
            raise StorageCorruptionError("entity revision decision time is naive")
        return decision.astimezone(UTC)

    @staticmethod
    def _derive_command_revision(
        request: RuntimeControlWriteRequest,
        prior: RuntimeCommandRecord | None,
        now: datetime,
        command_id: str,
    ) -> RuntimeCommandRecord | None:
        operation = request.operation
        if prior is None:
            if (
                operation.operation != "REGISTER_COMMAND"
                or operation.command.command_id != command_id
            ):
                return None
            if now >= operation.command.deadline:
                return RuntimeCommandRecord(
                    command=operation.command,
                    outcome="REJECTED",
                    acknowledged_at=now,
                    reason="command deadline expired before registration",
                )
            return RuntimeCommandRecord(command=operation.command, outcome="PENDING")

        if operation.operation == "REGISTER_COMMAND":
            return None
        if getattr(operation, "command_id", None) == command_id:
            if operation.operation == "CLAIM_START":
                return prior if prior.outcome == "PENDING" else None
            if operation.operation == "READY":
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="SUCCEEDED",
                    acknowledged_by=operation.owner_identity,
                    runtime_state="RUNNING",
                    acknowledged_at=now,
                )
            if operation.operation == "FAIL_START":
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="FAILED",
                    acknowledged_by=operation.owner_identity,
                    runtime_state="FAILED",
                    acknowledged_at=now,
                    reason=operation.reason,
                )
            if operation.operation == "BEGIN_STOP":
                if prior.command.operation == "STOP":
                    return prior if prior.outcome == "PENDING" else None
                return None
            if operation.operation == "CONFIRM_STOP":
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="SUCCEEDED",
                    acknowledged_by=operation.owner_identity,
                    runtime_state="STOPPED",
                    acknowledged_at=now,
                )
            if operation.operation == "REJECT_COMMAND":
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="REJECTED",
                    acknowledged_at=now,
                    reason=operation.reason,
                )
            if operation.operation == "EXPIRE_COMMAND":
                if operation.owner_identity is not None:
                    return RuntimeCommandRecord(
                        command=prior.command,
                        outcome="UNKNOWN",
                        acknowledged_at=now,
                        acknowledged_by=operation.owner_identity,
                        runtime_state="RECOVERY_REQUIRED",
                        reason="command expired while bound",
                    )
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="REJECTED",
                    acknowledged_at=now,
                    reason="command deadline expired",
                )
            return None

        if operation.operation == "BEGIN_STOP":
            if (
                prior.command.operation == "START"
                and prior.command.target_generation + 1 == operation.owner_identity.generation
            ):
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="FAILED",
                    acknowledged_by=operation.owner_identity,
                    runtime_state="STOPPING",
                    acknowledged_at=now,
                    reason="startup interrupted by STOP",
                )
            return None
        if operation.operation == "REQUIRE_RECOVERY":
            if (
                prior.command.target_generation + (1 if prior.command.operation == "START" else 0)
                != operation.owner_identity.generation
            ):
                return None
            if prior.outcome == "PENDING":
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="UNKNOWN",
                    acknowledged_at=now,
                    acknowledged_by=operation.owner_identity,
                    runtime_state="RECOVERY_REQUIRED",
                    reason=operation.reason,
                )
            return prior
        if operation.operation == "RECOVER_ABANDONED":
            if (
                prior.command.target_generation + (1 if prior.command.operation == "START" else 0)
                != operation.expected_owner_identity.generation
            ):
                return None
            if prior.outcome in ("PENDING", "UNKNOWN"):
                return RuntimeCommandRecord(
                    command=prior.command,
                    outcome="UNKNOWN",
                    acknowledged_at=now,
                    reason=operation.reason,
                )
            return prior
        return None

    @staticmethod
    def _derive_owner_revision(
        request: RuntimeControlWriteRequest,
        prior: RuntimeOwnerRecord | None,
        now: datetime,
        generation: int,
    ) -> RuntimeOwnerRecord | None:
        operation = request.operation
        if prior is None:
            if (
                operation.operation != "CLAIM_START"
                or operation.owner_identity.generation != generation
            ):
                return None
            return RuntimeOwnerRecord(
                identity=operation.owner_identity,
                process=operation.process_identity,
                state="STARTING",
                created_at=now,
                updated_at=now,
                resource_digest=operation.resource_digest,
                provider_recovery_capsule_digest=operation.provider_recovery_capsule_digest,
                execution_basis=operation.execution_basis,
            )
        identity = prior.identity
        if identity.generation != generation:
            return None
        if operation.operation in (
            "READY",
            "FAIL_START",
            "BEGIN_STOP",
            "CONFIRM_STOP",
            "REQUIRE_RECOVERY",
        ):
            if operation.owner_identity != identity:
                return None
            if operation.operation == "READY":
                return prior.model_copy(update={"state": "RUNNING", "updated_at": now})
            if operation.operation == "FAIL_START":
                return prior.model_copy(
                    update={
                        "state": "FAILED",
                        "updated_at": now,
                        "finished_at": now,
                        "reason": operation.reason,
                    }
                )
            if operation.operation == "BEGIN_STOP":
                return prior.model_copy(update={"state": "STOPPING", "updated_at": now})
            if operation.operation == "CONFIRM_STOP":
                return prior.model_copy(
                    update={
                        "state": "STOPPED",
                        "updated_at": now,
                        "finished_at": now,
                        "reason": None,
                    }
                )
            return prior.model_copy(
                update={"state": "RECOVERY_REQUIRED", "updated_at": now, "reason": operation.reason}
            )
        if operation.operation == "EXPIRE_COMMAND":
            if operation.owner_identity is None or operation.owner_identity != identity:
                return None
            return prior.model_copy(
                update={
                    "state": "RECOVERY_REQUIRED",
                    "updated_at": now,
                    "reason": "command expired",
                }
            )
        if operation.operation == "RECOVER_ABANDONED":
            if (
                operation.expected_owner_identity != identity
                or operation.provider_recovery_capsule_digest
                != prior.provider_recovery_capsule_digest
                or operation.execution_basis != prior.execution_basis
            ):
                return None
            if operation.state in ("STOPPED", "FAILED"):
                return prior.model_copy(
                    update={
                        "state": operation.state,
                        "updated_at": now,
                        "finished_at": now,
                        "reason": operation.reason,
                    }
                )
            return prior.model_copy(
                update={
                    "state": "RECOVERY_REQUIRED",
                    "updated_at": now,
                    "reason": operation.reason,
                }
            )
        return None

    def _bound_command(
        self, db: sqlite3.Connection, command_id: str, bound_id: str | None, operation: str
    ) -> RuntimeCommandRecord:
        if command_id != bound_id:
            raise RuntimeControlStoreConflict("command is not the active Runtime binding")
        result = self._required_command(db, command_id)
        if result.command.operation != operation:
            raise RuntimeControlStoreConflict("command operation does not match the binding")
        return result

    def _has_eligible_stop_proof(
        self, db: sqlite3.Connection, command_id: str, owner_identity: RuntimeOwnerIdentity
    ) -> bool:
        rows = db.execute(
            "SELECT revision,write_id FROM command_revisions WHERE command_id=? "
            "ORDER BY entity_revision LIMIT 32",
            (command_id,),
        ).fetchall()
        for storage_revision, write_id in rows:
            request = self._read_request_for_write(db, write_id, storage_revision)
            operation = request.operation
            if (
                operation.operation != "BEGIN_STOP"
                or operation.command_id != command_id
                or operation.owner_identity != owner_identity
            ):
                continue
            metadata = db.execute(
                "SELECT typeof(decision_at),length(CAST(decision_at AS BLOB)) "
                "FROM write_receipts WHERE write_id=?",
                (write_id,),
            ).fetchone()
            if metadata is None:
                raise StorageCorruptionError("BEGIN_STOP decision receipt is missing")
            self._check_payload_metadata(metadata[0], metadata[1], "decision time")
            decision_row = db.execute(
                "SELECT decision_at FROM write_receipts WHERE write_id=?", (write_id,)
            ).fetchone()
            if decision_row is None:
                raise StorageCorruptionError("BEGIN_STOP decision time is missing")
            try:
                decision_time = datetime.fromisoformat(
                    decision_row[0].replace("Z", "+00:00")
                ).astimezone(UTC)
            except (AttributeError, ValueError) as error:
                raise StorageCorruptionError("BEGIN_STOP decision time is malformed") from error
            command = self._required_command(db, command_id).command
            return command.requested_at <= decision_time < command.deadline
        return False

    def _load_owner(self, payload: str | None) -> RuntimeOwnerRecord | None:
        if payload is None:
            return None
        if len(payload.encode("utf-8")) > MAX_CONTROL_PAYLOAD_BYTES:
            raise StorageCorruptionError("stored Runtime owner exceeds the storage bound")
        try:
            return RuntimeOwnerRecord.model_validate_json(payload)
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored Runtime owner is malformed") from error

    def _check_owner(
        self, payload: str | None, identity: RuntimeOwnerIdentity, recovery_only: bool
    ) -> RuntimeOwnerRecord:
        owner = self._load_owner(payload)
        if owner is None or owner.identity != identity:
            raise RuntimeControlStoreConflict("owner identity or token is stale")
        if recovery_only:
            raise RuntimeControlStoreConflict("owner generation is fenced for recovery")
        return owner

    @staticmethod
    def _require_pending(
        record: RuntimeCommandRecord, operation: str, now: datetime | None = None
    ) -> None:
        if record.command.operation != operation or record.outcome != "PENDING":
            raise RuntimeControlStoreConflict("command is not pending for this operation")
        if now is not None and not record.command.requested_at <= now < record.command.deadline:
            raise RuntimeControlStoreConflict("command is outside its eligible deadline")

    @staticmethod
    def _canonical(model: object) -> str:
        return json.dumps(
            model.model_dump(mode="json"),  # type: ignore[attr-defined]
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    @staticmethod
    def _parse_command(payload: str) -> RuntimeCommandRecord:
        if len(payload.encode("utf-8")) > MAX_CONTROL_PAYLOAD_BYTES:
            raise StorageCorruptionError("stored Runtime command exceeds the storage bound")
        try:
            return RuntimeCommandRecord.model_validate_json(payload)
        except (ValidationError, ValueError, TypeError) as error:
            raise StorageCorruptionError("stored Runtime command is malformed") from error

    @staticmethod
    def _bound(payload: str) -> None:
        if len(payload.encode("utf-8")) > MAX_CONTROL_PAYLOAD_BYTES:
            raise ValueError("Runtime control payload exceeds the storage bound")

    @staticmethod
    def _check_payload_metadata(value_type: str, byte_count: int, kind: str) -> None:
        if value_type != "text" or type(byte_count) is not int or not 1 <= byte_count <= 65536:
            raise StorageCorruptionError(f"stored Runtime {kind} payload metadata is invalid")

    def _initialize(self) -> None:
        if self._path.is_symlink():
            raise UnsupportedStorageFormat("Runtime control path must not be a symlink")
        if self._path.exists() and not self._path.is_file():
            raise UnsupportedStorageFormat("Runtime control path must be a regular file")
        with self._connection(validate=False) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                objects = {
                    (r[0], r[1])
                    for r in db.execute(
                        "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                    )
                }
                if app_id == _APPLICATION_ID and version == _VERSION:
                    expected_objects = {("table", name) for name in _TABLES} | {
                        ("index", name) for name in _INDEXES
                    }
                    if objects != expected_objects:
                        raise UnsupportedStorageFormat(
                            "Runtime control schema has unexpected objects"
                        )
                    for table, ddl in _DDL.items():
                        row = db.execute(
                            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
                        ).fetchone()
                        if row is None or " ".join(row[0].split()).upper() != ddl.upper():
                            raise UnsupportedStorageFormat("Runtime control schema is unsupported")
                    for name, ddl in _INDEXES.items():
                        row = db.execute(
                            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
                        ).fetchone()
                        if row is None or " ".join(row[0].split()).upper() != ddl.upper():
                            raise UnsupportedStorageFormat("Runtime control index is unsupported")
                    self._validate_identity(db)
                    db.rollback()
                    return
                if app_id != 0 or version != 0 or objects:
                    raise UnsupportedStorageFormat(
                        "database format identity or version is unsupported"
                    )
                if self._existing_only:
                    db.rollback()
                    raise UnsupportedStorageFormat("Runtime control database is not initialized")
                for ddl in _DDL.values():
                    db.execute(ddl)
                for ddl in _INDEXES.values():
                    db.execute(ddl)
                db.executemany(
                    "INSERT INTO metadata VALUES (?,?)",
                    (
                        ("format_id", _FORMAT_ID),
                        ("format_version", "1"),
                        ("runtime_id", self._runtime_id),
                        ("mode", self._mode),
                    ),
                )
                db.execute(
                    "INSERT INTO control_head(singleton,runtime_id,revision,last_generation,"
                    "owner_generation,owner_revision,owner_json,start_command_id,stop_command_id,"
                    "recovery_only) VALUES (1,?,0,0,NULL,NULL,NULL,NULL,NULL,0)",
                    (self._runtime_id,),
                )
                db.execute(f"PRAGMA application_id={_APPLICATION_ID}")
                db.execute(f"PRAGMA user_version={_VERSION}")
                db.commit()
            except sqlite3.OperationalError as error:
                if db.in_transaction:
                    db.rollback()
                self._raise_database_error(error)
            except sqlite3.DatabaseError as error:
                if db.in_transaction:
                    db.rollback()
                raise StorageCorruptionError(
                    "could not initialize Runtime control database"
                ) from error

    @contextmanager
    def _connection(self, *, validate: bool = True) -> Iterator[sqlite3.Connection]:
        db: sqlite3.Connection | None = None
        try:
            if self._existing_only:
                uri_path = quote(str(self._path), safe="/")
                db = sqlite3.connect(
                    f"file:{uri_path}?mode=rw",
                    uri=True,
                    timeout=self._timeout,
                    isolation_level=None,
                )
            else:
                db = sqlite3.connect(self._path, timeout=self._timeout, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute(f"PRAGMA busy_timeout={int(self._timeout * 1000)}")
            if validate and (
                db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != _VERSION
            ):
                raise UnsupportedStorageFormat("Runtime control format identity changed")
            yield db
        except sqlite3.OperationalError as error:
            self._raise_database_error(error)
        except sqlite3.DatabaseError as error:
            raise StorageCorruptionError("Runtime control database operation failed") from error
        finally:
            if db is not None:
                db.close()

    def _validate_identity(self, db: sqlite3.Connection) -> None:
        if (
            db.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
            or db.execute("PRAGMA user_version").fetchone()[0] != _VERSION
        ):
            raise UnsupportedStorageFormat("Runtime control format identity changed")
        metadata_rows = db.execute(
            "SELECT typeof(key),length(CAST(key AS BLOB)),typeof(value),"
            "length(CAST(value AS BLOB)) FROM metadata LIMIT 5"
        ).fetchall()
        if len(metadata_rows) != 4 or any(
            key_type != "text"
            or type(key_size) is not int
            or not 1 <= key_size <= 64
            or value_type != "text"
            or type(value_size) is not int
            or not 1 <= value_size <= 128
            for key_type, key_size, value_type, value_size in metadata_rows
        ):
            raise UnsupportedStorageFormat("Runtime control metadata is malformed")
        metadata = dict(db.execute("SELECT key,value FROM metadata").fetchall())
        if metadata != {
            "format_id": _FORMAT_ID,
            "format_version": "1",
            "runtime_id": self._runtime_id,
            "mode": self._mode,
        }:
            raise UnsupportedStorageFormat("Runtime control identity or metadata is unsupported")

    @staticmethod
    def _raise_database_error(error: sqlite3.OperationalError) -> None:
        code = getattr(error, "sqlite_errorcode", 0)
        if code and code & 0xFF in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
            sqlite3.SQLITE_FULL,
        ):
            raise StorageUnavailable("Runtime control database is busy or unavailable") from error
        raise StorageCorruptionError("Runtime control database operation failed") from error

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                self._validate_identity(db)
                yield db
                db.commit()
            except Exception:
                if db.in_transaction:
                    db.rollback()
                raise


__all__ = ["SQLiteRuntimeControlStore"]
