import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RecoverAbandoned,
    RegisterCommand,
    RejectCommand,
    RuntimeControlOperation,
    RuntimeControlWriteRequest,
    validate_runtime_control_request,
)
from agent_harness.state.runtime_control_history import (
    RuntimeControlHistoryObservation,
    RuntimeControlOwnerRevision,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

NOW = datetime(2026, 10, 25, tzinfo=UTC)


def _command(
    command_id: str,
    operation: Literal["START", "STOP"] = "START",
    generation: int = 0,
) -> RuntimeCommand:
    return RuntimeCommand(
        command_id=command_id,
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation=operation,
        target_generation=generation,
        requested_at=NOW,
        deadline=NOW + timedelta(minutes=1),
    )


def _write(
    store: SQLiteRuntimeControlStore,
    write_id: str,
    expected: int,
    operation: RuntimeControlOperation,
) -> None:
    if (
        isinstance(operation, RegisterCommand)
        and store.mode == "PRODUCT_DISPATCH"
        and operation.command.operation == "START"
        and operation.command.execution_basis is None
    ):
        operation = operation.model_copy(
            update={
                "command": operation.command.model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
            }
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id=write_id,
            runtime_id="runtime.test",
            expected_revision=expected,
            operation=operation,
        )
    )


@pytest.mark.parametrize("mode", ["EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH", "PRODUCT_DISPATCH"])
def test_global_cutoff_selects_independent_owner_and_command_facts(
    tmp_path: Path, mode: str
) -> None:
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", mode=mode, clock=lambda: NOW
    )
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    _write(store, "write.other", 1, RegisterCommand(command=_command("command.other")))
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    _write(
        store,
        "write.claim",
        2,
        ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
            ),
            resource_digest="a" * 64 if mode == "PRODUCT_DISPATCH" else None,
            provider_recovery_capsule_digest="b" * 64 if mode == "PRODUCT_DISPATCH" else None,
            execution_basis="FIXED_FAKE_V1" if mode == "PRODUCT_DISPATCH" else None,
        ),
    )
    _write(store, "write.ready", 3, Ready(command_id="command.start", owner_identity=identity))

    at_claim = store.get_history_at(3, owner_generation=1, command_id="command.start")
    assert at_claim is not None
    assert at_claim.owner is not None and at_claim.owner.storage_revision == 3
    assert at_claim.owner.record.state == "STARTING"
    assert at_claim.owner.record.provider_recovery_capsule_digest == (
        "b" * 64 if mode == "PRODUCT_DISPATCH" else None
    )
    assert at_claim.owner.record.execution_basis == (
        "FIXED_FAKE_V1" if mode == "PRODUCT_DISPATCH" else None
    )
    assert at_claim.command is not None and at_claim.command.storage_revision == 3
    assert at_claim.command.record.outcome == "PENDING"
    at_ready = store.get_history_at(4, owner_generation=1, command_id="command.start")
    assert at_ready is not None
    assert at_ready.owner is not None and at_ready.owner.record.state == "RUNNING"
    assert at_ready.owner.record.provider_recovery_capsule_digest == (
        "b" * 64 if mode == "PRODUCT_DISPATCH" else None
    )
    assert at_ready.owner.record.execution_basis == (
        "FIXED_FAKE_V1" if mode == "PRODUCT_DISPATCH" else None
    )
    assert at_ready.command is not None and at_ready.command.record.outcome == "SUCCEEDED"

    unrelated = store.get_history_at(4, owner_generation=1, command_id="command.other")
    assert unrelated is not None
    assert unrelated.command is not None and unrelated.command.storage_revision == 2
    assert unrelated.command.record.command.command_id == "command.other"
    before_owner = store.get_history_at(2, owner_generation=1, command_id="command.start")
    assert before_owner is not None and before_owner.owner is None
    assert before_owner.command is not None and before_owner.command.storage_revision == 1
    assert store.get_history_at(99, owner_generation=1, command_id="command.start") is None


def test_history_preserves_stopped_and_abandoned_generations(tmp_path: Path) -> None:
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", mode="FIXTURE_DISPATCH", clock=lambda: NOW
    )
    _write(store, "write.start.1", 0, RegisterCommand(command=_command("command.start.1")))
    owner1 = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    _write(
        store,
        "write.claim.1",
        1,
        ClaimStart(
            command_id="command.start.1",
            owner_identity=owner1,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=20, start_time_ticks=3
            ),
        ),
    )
    _write(store, "write.ready.1", 2, Ready(command_id="command.start.1", owner_identity=owner1))
    stop = _command("command.stop.1", operation="STOP", generation=1)
    _write(store, "write.stop.1", 3, RegisterCommand(command=stop))
    _write(
        store,
        "write.begin.stop.1",
        4,
        BeginStop(command_id="command.stop.1", owner_identity=owner1),
    )
    _write(
        store,
        "write.confirm.stop.1",
        5,
        ConfirmStop(command_id="command.stop.1", owner_identity=owner1),
    )
    first = store.get_history_at(6, owner_generation=1, command_id="command.stop.1")
    assert first is not None and first.owner is not None and first.owner.record.state == "STOPPED"
    assert first.command is not None and first.command.record.outcome == "SUCCEEDED"

    _write(
        store,
        "write.start.2",
        6,
        RegisterCommand(command=_command("command.start.2", generation=1)),
    )
    owner2 = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=2, owner_token="b" * 64)
    _write(
        store,
        "write.claim.2",
        7,
        ClaimStart(
            command_id="command.start.2",
            owner_identity=owner2,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=21, start_time_ticks=4
            ),
        ),
    )
    _write(
        store,
        "write.recover.2",
        8,
        RecoverAbandoned(
            expected_owner_identity=owner2,
            observer_process=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=22, start_time_ticks=5
            ),
            state="STOPPED",
            reason="owner process was abandoned",
        ),
    )
    recovered = store.get_history_at(9, owner_generation=2, command_id="command.start.2")
    assert recovered is not None and recovered.owner is not None
    assert recovered.owner.record.state == "STOPPED"
    _write(
        store,
        "write.start.3",
        9,
        RegisterCommand(command=_command("command.start.3", generation=2)),
    )
    owner3 = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=3, owner_token="c" * 64)
    _write(
        store,
        "write.claim.3",
        10,
        ClaimStart(
            command_id="command.start.3",
            owner_identity=owner3,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=23, start_time_ticks=6
            ),
        ),
    )
    old = store.get_history_at(11, owner_generation=1, command_id="command.start.1")
    assert old is not None and old.owner is not None and old.owner.record.state == "STOPPED"


def test_history_models_validate_links_and_are_frozen(tmp_path: Path) -> None:
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime-history-model.sqlite",
        "runtime.test",
        clock=lambda: NOW,
    )
    receipt = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.model",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=_command("command.model")),
        )
    )
    value = RuntimeControlHistoryObservation(
        runtime_id="runtime.test",
        revision=receipt.revision,
        owner_generation=1,
        command_id="command.model",
        receipt=receipt,
        owner=None,
        command=None,
    )
    assert RuntimeControlHistoryObservation.model_validate_json(value.model_dump_json()) == value
    assert RuntimeControlHistoryObservation.model_json_schema()["additionalProperties"] is False
    with pytest.raises(ValidationError):
        value.revision = 2
    with pytest.raises(ValidationError):
        RuntimeControlHistoryObservation(
            runtime_id="runtime.test",
            revision=2,
            owner_generation=1,
            command_id="command.model",
            receipt=receipt,
        )


def test_history_models_reject_owner_command_and_cutoff_mismatches(tmp_path: Path) -> None:
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: NOW
    )
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="d" * 64)
    _write(
        store,
        "write.claim",
        1,
        ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=30, start_time_ticks=7
            ),
        ),
    )
    source = store.get_history_at(2, owner_generation=1, command_id="command.start")
    assert source is not None and source.owner is not None and source.command is not None
    alternatives = [
        source.owner.model_copy(
            update={
                "record": source.owner.record.model_copy(
                    update={
                        "identity": source.owner.record.identity.model_copy(
                            update={"runtime_id": "runtime.other"}
                        )
                    }
                )
            }
        ),
        source.owner.model_copy(
            update={
                "record": source.owner.record.model_copy(
                    update={
                        "identity": source.owner.record.identity.model_copy(
                            update={"generation": 2}
                        )
                    }
                )
            }
        ),
    ]
    for owner in alternatives:
        with pytest.raises(ValidationError, match="history owner"):
            RuntimeControlHistoryObservation(**(source.model_dump() | {"owner": owner}))
    changed_command = source.command.model_copy(
        update={
            "record": source.command.record.model_copy(
                update={
                    "command": source.command.record.command.model_copy(
                        update={"command_id": "command.other"}
                    )
                }
            )
        }
    )
    with pytest.raises(ValidationError, match="history command"):
        RuntimeControlHistoryObservation(**(source.model_dump() | {"command": changed_command}))
    with pytest.raises(ValidationError, match="history owner"):
        RuntimeControlHistoryObservation(
            **(
                source.model_dump()
                | {
                    "owner": RuntimeControlOwnerRevision(
                        storage_revision=3, record=source.owner.record
                    )
                }
            )
        )
    for invalid in (True, 1.0, "2", 0, 2**63):
        with pytest.raises(ValidationError):
            RuntimeControlHistoryObservation(
                runtime_id="runtime.test",
                revision=cast(int, invalid),
                owner_generation=1,
                command_id="command.start",
                receipt=source.receipt,
            )


@pytest.mark.parametrize("revision", [True, 1.0, "1", 0, 2**63])
def test_history_rejects_invalid_revision_before_database_read(
    tmp_path: Path, revision: int
) -> None:
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: NOW
    )

    with patch.object(store, "_connection", side_effect=AssertionError("connection opened")):
        with pytest.raises(ValueError, match="revision must be"):
            store.get_history_at(revision, owner_generation=1, command_id="command.test")


def test_history_refuses_selected_chain_revision_mismatch_with_sanitized_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    db = sqlite3.connect(path)
    try:
        db.execute("UPDATE command_revisions SET revision=2 WHERE command_id='command.start'")
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError) as error:
        store.get_history_at(1, owner_generation=1, command_id="command.start")
    assert str(error.value) == "Runtime command revision receipt is missing"
    assert "command.start" not in str(error.value)


def test_history_checks_receipt_and_command_expected_global_revision_bindings(
    tmp_path: Path,
) -> None:
    receipt_path = tmp_path / "receipt.sqlite"
    receipt_store = SQLiteRuntimeControlStore(receipt_path, "runtime.test", clock=lambda: NOW)
    _write(
        receipt_store,
        "write.register",
        0,
        RegisterCommand(command=_command("command.receipt")),
    )
    db = sqlite3.connect(receipt_path)
    try:
        raw = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id='write.register'"
        ).fetchone()[0]
        request = json.loads(raw)
        request["expected_revision"] = 1
        db.execute(
            "UPDATE write_receipts SET request_json=? WHERE write_id='write.register'",
            (receipt_store._canonical(validate_runtime_control_request(request)),),
        )
        db.commit()
    finally:
        db.close()
    with pytest.raises(StorageCorruptionError, match="receipt expected revision is inconsistent"):
        receipt_store.get_history_at(1, owner_generation=1, command_id="command.receipt")

    command_path = tmp_path / "command.sqlite"
    command_store = SQLiteRuntimeControlStore(command_path, "runtime.test", clock=lambda: NOW)
    _write(
        command_store,
        "write.stop",
        0,
        RegisterCommand(command=_command("command.stop", operation="STOP", generation=1)),
    )
    _write(
        command_store,
        "write.reject",
        1,
        RejectCommand(command_id="command.stop", reason="not selected"),
    )
    db = sqlite3.connect(command_path)
    try:
        raw = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id='write.reject'"
        ).fetchone()[0]
        request = json.loads(raw)
        request["expected_revision"] = 0
        db.execute(
            "UPDATE write_receipts SET request_json=? WHERE write_id='write.reject'",
            (command_store._canonical(validate_runtime_control_request(request)),),
        )
        db.commit()
    finally:
        db.close()
    with pytest.raises(StorageCorruptionError, match="command request revision is inconsistent"):
        command_store.get_history_at(1, owner_generation=1, command_id="command.stop")


def test_history_refuses_post_cutoff_oversized_chain_payload(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    _write(store, "write.stop", 0, RegisterCommand(command=_command("command.stop", "STOP", 1)))
    _write(store, "write.reject", 1, RejectCommand(command_id="command.stop", reason="test"))
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(
            "UPDATE command_revisions SET payload=? WHERE command_id='command.stop' "
            "AND entity_revision=2",
            ("x" * 70000,),
        )
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError, match="payload metadata is invalid"):
        store.get_history_at(1, owner_generation=1, command_id="command.stop")


def test_history_validates_post_cutoff_owner_arithmetic_and_does_not_write(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="b" * 64)
    _write(
        store,
        "write.claim",
        1,
        ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=11, start_time_ticks=2
            ),
        ),
    )
    before = path.read_bytes()
    assert store.get_history_at(1, owner_generation=1, command_id="command.start") is not None
    assert path.read_bytes() == before
    assert store.get_history_at(99, owner_generation=1, command_id="command.start") is None
    assert path.read_bytes() == before

    db = sqlite3.connect(path)
    try:
        raw = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id='write.claim'"
        ).fetchone()[0]
        request = json.loads(raw)
        request["expected_revision"] = 0
        db.execute(
            "UPDATE write_receipts SET request_json=? WHERE write_id='write.claim'",
            (store._canonical(validate_runtime_control_request(request)),),
        )
        db.commit()
    finally:
        db.close()
    corrupt = path.read_bytes()
    with pytest.raises(StorageCorruptionError, match="owner request revision is inconsistent"):
        store.get_history_at(1, owner_generation=1, command_id="command.start")
    assert path.read_bytes() == corrupt


def test_history_does_not_materialize_unselected_global_receipt_payloads(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    _write(store, "write.other", 1, RegisterCommand(command=_command("command.other")))
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(
            "UPDATE write_receipts SET receipt_json=? WHERE write_id='write.other'",
            ("x" * 70000,),
        )
        db.commit()
    finally:
        db.close()

    result = store.get_history_at(1, owner_generation=1, command_id="command.start")
    assert result is not None and result.receipt.write_id == "write.start"


def test_history_keeps_one_snapshot_across_a_competing_commit(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    writer = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    _write(writer, "write.start", 0, RegisterCommand(command=_command("command.start")))
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA journal_mode=WAL")
    finally:
        db.close()

    class SnapshotStore(SQLiteRuntimeControlStore):
        callback: Callable[[], None] | None = None

        def _validate_identity(self, connection: sqlite3.Connection) -> None:
            super()._validate_identity(connection)
            callback = self.callback
            if callback is not None:
                self.callback = None
                callback()

    reader = SnapshotStore(path, "runtime.test", clock=lambda: NOW)
    reader.callback = lambda: _write(
        writer,
        "write.concurrent",
        1,
        RegisterCommand(command=_command("command.concurrent")),
    )
    assert reader.get_history_at(2, owner_generation=1, command_id="command.concurrent") is None
    observation = reader.get_history_at(2, owner_generation=1, command_id="command.concurrent")
    assert observation is not None and observation.receipt.write_id == "write.concurrent"
    assert writer.get_receipt("write.concurrent") is not None


def test_history_checks_mode_identity_inside_read_transaction(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: NOW)
    db = sqlite3.connect(path)
    try:
        db.execute("UPDATE metadata SET value='FIXTURE_DISPATCH' WHERE key='mode'")
        db.commit()
    finally:
        db.close()

    with pytest.raises(
        UnsupportedStorageFormat, match="Runtime control identity or metadata is unsupported"
    ):
        store.get_history_at(1, owner_generation=1, command_id="command.start")


def test_history_begins_before_identity_validation(tmp_path: Path) -> None:
    class GuardStore(SQLiteRuntimeControlStore):
        def _validate_identity(self, connection: sqlite3.Connection) -> None:
            assert connection.in_transaction
            super()._validate_identity(connection)

    store = GuardStore(tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: NOW)
    _write(store, "write.start", 0, RegisterCommand(command=_command("command.start")))
    assert store.get_history_at(1, owner_generation=1, command_id="command.start") is not None


def test_history_busy_database_error_is_sanitized(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", timeout=0.01, clock=lambda: NOW)
    lock = sqlite3.connect(path, isolation_level=None)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        with pytest.raises(StorageUnavailable, match="Runtime control database is busy"):
            store.get_history_at(1, owner_generation=1, command_id="command.start")
    finally:
        lock.rollback()
        lock.close()
