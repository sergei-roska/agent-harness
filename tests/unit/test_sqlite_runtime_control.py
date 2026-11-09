import json
import os
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from pathlib import Path
from threading import Barrier
from typing import Literal

import pytest
from pydantic import ValidationError

import agent_harness.state.sqlite_runtime_control as runtime_control_module
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
)
from agent_harness.state import (
    RuntimeControlCommandCursor,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
    SQLiteRuntimeControlStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    ExpireCommand,
    FailStart,
    Ready,
    RecoverAbandoned,
    RegisterCommand,
    RejectCommand,
    RequireRecovery,
)


class _CrashStore(SQLiteRuntimeControlStore):
    phase = "before"

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if self.phase == "before":
                db.rollback()
                os._exit(71)
            db.commit()
            os._exit(72)


def _crash_write(path: str, request_json: str, phase: str) -> None:
    store = _CrashStore(
        Path(path), "runtime.test", clock=lambda: datetime(2026, 10, 25, tzinfo=UTC)
    )
    store.phase = phase
    store.apply(RuntimeControlWriteRequest.model_validate_json(request_json))


def command() -> RuntimeCommand:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    return RuntimeCommand.model_validate(
        {
            "command_id": "command.start",
            "runtime_id": "runtime.test",
            "actor_ref": "actor.test",
            "operation": "START",
            "target_generation": 0,
            "requested_at": now,
            "deadline": now + timedelta(seconds=60),
        }
    )


_MODES = ("EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH", "PRODUCT_DISPATCH")
_RESOURCE_DIGEST = "a" * 64
_CAPSULE_DIGEST = "b" * 64


def test_default_mode_remains_empty_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test")

    assert store.mode == "EMPTY_OWNER_ONLY"
    assert SQLiteRuntimeControlStore(path, "runtime.test").mode == "EMPTY_OWNER_ONLY"


@pytest.mark.parametrize("mode", _MODES)
def test_mode_initializes_and_reopens_with_exact_metadata(tmp_path: Path, mode: str) -> None:
    path = tmp_path / f"{mode}.sqlite"
    clock_calls: list[None] = []

    def clock() -> datetime:
        clock_calls.append(None)
        return datetime(2026, 10, 25, tzinfo=UTC)

    store = SQLiteRuntimeControlStore(path, "runtime.test", mode=mode, clock=clock)
    assert store.mode == mode and not clock_calls

    db = sqlite3.connect(path)
    try:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
        application_id = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
    finally:
        db.close()
    assert application_id == 1096111179 and version == 1
    assert metadata == {
        "format_id": "agent-harness-runtime-control",
        "format_version": "1",
        "runtime_id": "runtime.test",
        "mode": mode,
    }
    assert SQLiteRuntimeControlStore(path, "runtime.test", mode=mode).mode == mode


@pytest.mark.parametrize("mode", [True, None, 1, "product_dispatch", "PRODUCT_DISPATCH "])
def test_invalid_mode_fails_before_path_io_or_clock(tmp_path: Path, mode: object) -> None:
    parent = tmp_path / "not-created"
    path = parent / "runtime.sqlite"
    clock_calls: list[None] = []

    def clock() -> datetime:
        clock_calls.append(None)
        return datetime.now(UTC)

    with pytest.raises(ValueError, match="mode must be"):
        SQLiteRuntimeControlStore(
            path,
            "runtime.test",
            mode=mode,  # type: ignore[arg-type]
            clock=clock,
        )

    assert not parent.exists()
    assert not clock_calls


@pytest.mark.parametrize(
    ("stored_mode", "requested_mode"),
    [(stored, requested) for stored in _MODES for requested in _MODES if stored != requested],
)
def test_cross_mode_reopen_refuses_without_changing_database_or_receipt(
    tmp_path: Path, stored_mode: str, requested_mode: str
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", mode=stored_mode)
    request = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )
    expected_receipt = store.apply(request)
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(path, "runtime.test", mode=requested_mode)

    assert path.read_bytes() == before
    assert store.get_receipt(request.write_id) == expected_receipt
    assert store.get_head().revision == 1


def test_older_mode_simulation_rejects_product_file_without_reinterpretation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "product.sqlite"
    SQLiteRuntimeControlStore(path, "runtime.test", mode="PRODUCT_DISPATCH")
    before = path.read_bytes()
    monkeypatch.setattr(
        runtime_control_module, "_SUPPORTED_MODES", ("EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH")
    )

    with pytest.raises(ValueError, match="mode must be"):
        SQLiteRuntimeControlStore(path, "runtime.test", mode="PRODUCT_DISPATCH")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(path, "runtime.test")

    assert path.read_bytes() == before


def test_cached_product_store_refuses_mode_change_for_reads_and_writes(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", mode="PRODUCT_DISPATCH")
    db = sqlite3.connect(path)
    try:
        db.execute("UPDATE metadata SET value='FIXTURE_DISPATCH' WHERE key='mode'")
        db.commit()
    finally:
        db.close()
    tampered = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        store.get_head()
    assert path.read_bytes() == tampered
    with pytest.raises(UnsupportedStorageFormat):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.register",
                runtime_id="runtime.test",
                expected_revision=0,
                operation=RegisterCommand(command=command()),
            )
        )
    assert path.read_bytes() == tampered


def test_concurrent_initialization_with_different_modes_has_one_exact_winner(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    barrier = Barrier(2)

    def initialize(mode: str) -> tuple[str, SQLiteRuntimeControlStore | None]:
        barrier.wait()
        try:
            return "initialized", SQLiteRuntimeControlStore(
                path, "runtime.test", mode=mode, timeout=5
            )
        except UnsupportedStorageFormat:
            return "mismatch", None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(initialize, ("EMPTY_OWNER_ONLY", "PRODUCT_DISPATCH")))

    statuses = sorted(status for status, _store in results)
    winners = [store for status, store in results if status == "initialized"]
    assert statuses == ["initialized", "mismatch"] and len(winners) == 1
    assert winners[0] is not None
    assert winners[0].mode in ("EMPTY_OWNER_ONLY", "PRODUCT_DISPATCH")
    db = sqlite3.connect(path)
    try:
        metadata = dict(db.execute("SELECT key,value FROM metadata"))
    finally:
        db.close()
    assert metadata["mode"] == winners[0].mode


def test_register_command_and_original_replay(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    request = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )

    original = store.apply(request)

    assert original.revision == 1
    assert len(original.command_refs) == 1
    assert store.apply(request) == original
    assert store.get_receipt("write.register") == original
    saved_command = store.get_command("command.start")
    assert saved_command is not None and saved_command.outcome == "PENDING"
    assert store.get_head().revision == 1


def test_stale_global_cas_does_not_append_receipt(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    request = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )
    store.apply(request)
    stale = request.model_copy(update={"write_id": "write.stale"})

    with pytest.raises(RuntimeControlStoreConflict):
        store.apply(stale)

    assert store.get_receipt("write.stale") is None
    assert store.get_head().revision == 1


def test_identical_command_with_new_write_id_gets_independent_global_receipt(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    first = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )
    store.apply(first)
    duplicate = RuntimeControlWriteRequest(
        write_id="write.register.again",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=RegisterCommand(command=command()),
    )

    result = store.apply(duplicate)

    assert result.result == "ALREADY_REGISTERED"
    assert result.revision == 2
    assert len(result.command_refs) == 1 and result.command_refs[0].revision == 1
    assert result.original_registration is not None
    assert result.original_registration.revision == 1
    assert store.get_head().revision == 2
    saved_command = store.get_command("command.start")
    assert saved_command is not None and saved_command.outcome == "PENDING"


def test_duplicate_registration_after_command_transition_keeps_original_reference(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="c" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
                ),
            ),
        )
    )
    duplicate = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.duplicate",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=RegisterCommand(command=command()),
        )
    )

    assert duplicate.result == "ALREADY_REGISTERED"
    assert duplicate.command_refs[0].revision == 1
    assert duplicate.original_registration == duplicate.command_refs[0]
    assert store.get_receipt("write.register") is not None
    assert store.get_receipt("write.register.duplicate") == duplicate


def test_command_revision_payload_must_match_its_semantic_request(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="d" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=9, start_time_ticks=1
                ),
            ),
        )
    )
    db = sqlite3.connect(path)
    try:
        db.execute(
            "UPDATE command_revisions SET payload=? "
            "WHERE command_id='command.start' AND entity_revision=2",
            (
                '{"command":'
                + store._canonical(command())
                + ',"outcome":"REJECTED","acknowledged_at":"2026-10-25T00:00:00Z",'
                '"reason":"corrupted","acknowledged_by":null,"runtime_state":null}',
            ),
        )
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError):
        store.get_command("command.start")


def test_receipt_command_reference_must_point_to_its_creating_revision(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    receipt = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="f" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    altered = receipt.model_copy(
        update={"command_refs": (receipt.command_refs[0].model_copy(update={"revision": 2}),)}
    )
    db = sqlite3.connect(path)
    try:
        db.execute(
            "UPDATE write_receipts SET receipt_json=? WHERE write_id='write.register'",
            (store._canonical(altered),),
        )
        db.execute(
            "UPDATE receipt_command_refs SET entity_revision=2 WHERE write_id='write.register'"
        )
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError):
        store.get_receipt("write.register")


@pytest.mark.parametrize("corruption", ["payload", "missing_predecessor"])
def test_receipt_read_and_exact_replay_validate_complete_entity_chain(
    tmp_path: Path, corruption: str
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / f"runtime-{corruption}.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="b" * 64)
    claim_request = RuntimeControlWriteRequest(
        write_id="write.claim",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=15, start_time_ticks=1
            ),
        ),
    )
    store.apply(claim_request)
    db = sqlite3.connect(path)
    try:
        if corruption == "payload":
            bad_record = RuntimeCommandRecord(
                command=command(),
                outcome="REJECTED",
                acknowledged_at=now,
                reason="corrupted claim outcome",
            )
            db.execute(
                "UPDATE command_revisions SET payload=? "
                "WHERE command_id='command.start' AND entity_revision=2",
                (store._canonical(bad_record),),
            )
        else:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute(
                "DELETE FROM command_revisions "
                "WHERE command_id='command.start' AND entity_revision=1"
            )
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError):
        store.get_receipt("write.claim")
    with pytest.raises(StorageCorruptionError):
        store.get_receipt("write.register")
    with pytest.raises(StorageCorruptionError):
        store.apply(claim_request)


def test_command_pages_use_exclusive_global_revision_continuation(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    for index in range(3):
        cmd = RuntimeCommand(
            command_id=f"command.start.{index}",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        store.apply(
            RuntimeControlWriteRequest(
                write_id=f"write.register.{index}",
                runtime_id="runtime.test",
                expected_revision=index,
                operation=RegisterCommand(command=cmd),
            )
        )

    first = store.list_commands(limit=1)
    second = store.list_commands(after=first.next_cursor, limit=1)

    assert len(first.records) == 1 and first.records[0].storage_revision == 1
    assert first.next_cursor == RuntimeControlCommandCursor(
        storage_revision=1, command_id="command.start.0"
    )
    assert len(second.records) == 1 and second.records[0].storage_revision == 2


def test_command_page_never_exceeds_limit_at_two_command_revision_cohort(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    for index in range(124):
        filler = RuntimeCommand(
            command_id=f"command.filler.{index}",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        store.apply(
            RuntimeControlWriteRequest(
                write_id=f"write.filler.{index}",
                runtime_id="runtime.test",
                expected_revision=index,
                operation=RegisterCommand(command=filler),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.start",
            runtime_id="runtime.test",
            expected_revision=124,
            operation=RegisterCommand(command=command()),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="7" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=125,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=11, start_time_ticks=1
                ),
            ),
        )
    )
    stop = RuntimeCommand(
        command_id="command.stop",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="STOP",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(seconds=60),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.stop",
            runtime_id="runtime.test",
            expected_revision=126,
            operation=RegisterCommand(command=stop),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.begin.stop",
            runtime_id="runtime.test",
            expected_revision=127,
            operation=BeginStop(command_id="command.stop", owner_identity=identity),
        )
    )

    cursor = RuntimeControlCommandCursor(storage_revision=127, command_id="zzzz")
    page = store.list_commands(after=cursor, limit=1)
    reopened = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    following = reopened.list_commands(after=page.next_cursor, limit=1)

    assert len(page.records) == 1
    assert page.records[0].record.command.command_id == "command.start"
    assert page.next_cursor == RuntimeControlCommandCursor(
        storage_revision=128, command_id="command.start"
    )
    assert len(following.records) == 1
    assert following.records[0].record.command.command_id == "command.stop"
    assert following.next_cursor is None

    wide_page = store.list_commands(limit=128)
    wide_following = reopened.list_commands(after=wide_page.next_cursor, limit=128)
    assert len(wide_page.records) == 128
    assert wide_page.next_cursor == RuntimeControlCommandCursor(
        storage_revision=128, command_id="command.start"
    )
    assert [record.record.command.command_id for record in wide_following.records] == [
        "command.stop"
    ]


def test_command_cursor_rejects_invalid_id_and_revision(tmp_path: Path) -> None:
    store = SQLiteRuntimeControlStore(tmp_path / "runtime.sqlite", "runtime.test")
    with pytest.raises(ValueError):
        store.list_commands(
            after=RuntimeControlCommandCursor.model_construct(
                storage_revision=0, command_id="command.valid"
            )
        )
    with pytest.raises(ValueError):
        store.list_commands(
            after=RuntimeControlCommandCursor.model_construct(storage_revision=1, command_id="")
        )
    with pytest.raises(ValueError):
        store.list_commands(
            after=RuntimeControlCommandCursor.model_construct(
                storage_revision=2**63, command_id="command.valid"
            )
        )


def test_constructor_busy_is_unavailable_with_operational_cause(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    SQLiteRuntimeControlStore(path, "runtime.test")
    blocker = sqlite3.connect(path, timeout=0.01, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(StorageUnavailable) as error:
            SQLiteRuntimeControlStore(path, "runtime.test", timeout=0.01)
    finally:
        blocker.rollback()
        blocker.close()

    assert isinstance(error.value.__cause__, sqlite3.OperationalError)


def test_start_claim_and_ready_are_atomic_lifecycle_revisions(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    cmd = command()
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=cmd),
        )
    )
    claimed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef",
                    pid=10,
                    start_time_ticks=1,
                ),
            ),
        )
    )

    assert claimed.revision == 2
    claimed_owner = store.get_head().owner
    assert claimed_owner is not None and claimed_owner.state == "STARTING"
    ready = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )

    assert len(ready.command_refs) == 1
    assert ready.owner_ref is not None


def test_product_claim_and_recovery_retain_exact_fixed_resource_digest(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "product.sqlite",
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    start = command().model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.product",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=start),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    with pytest.raises(RuntimeControlStoreConflict, match="requires a fixed resource digest"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.claim.product.missing",
                runtime_id="runtime.test",
                expected_revision=1,
                operation=ClaimStart(
                    command_id=start.command_id,
                    owner_identity=identity,
                    process_identity=process,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.product",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id=start.command_id,
                owner_identity=identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None and owner.resource_digest == _RESOURCE_DIGEST
    assert owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    assert owner.execution_basis == "FIXED_FAKE_V1"
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready.product",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id=start.command_id, owner_identity=identity),
        )
    )
    observer = LocalProcessIdentity(
        boot_id="fedcba98-7654-3210-fedc-ba9876543210", pid=9, start_time_ticks=2
    )
    with pytest.raises(RuntimeControlStoreConflict, match="execution basis"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.product.missing-basis",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="missing basis",
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                ),
            )
        )
    unsupported_recovery = RecoverAbandoned(
        expected_owner_identity=identity,
        observer_process=observer,
        state="RECOVERY_REQUIRED",
        reason="unsupported basis",
        resource_digest=_RESOURCE_DIGEST,
        provider_recovery_capsule_digest=_CAPSULE_DIGEST,
        execution_basis="FIXED_FAKE_V1",
    ).model_dump()
    unsupported_recovery["execution_basis"] = "PROCESS_BOUND_V1"
    with pytest.raises(ValidationError):
        RecoverAbandoned.model_validate(unsupported_recovery)
    with pytest.raises(RuntimeControlStoreConflict, match="does not match the abandoned owner"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.product.mismatch",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="resource mismatch",
                    resource_digest="b" * 64,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                ),
            )
        )
    with pytest.raises(
        RuntimeControlStoreConflict,
        match="provider recovery capsule digest does not match the abandoned owner",
    ):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.product.missing-capsule-digest",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="capsule digest missing",
                    resource_digest=_RESOURCE_DIGEST,
                ),
            )
        )
    with pytest.raises(
        RuntimeControlStoreConflict,
        match="provider recovery capsule digest does not match the abandoned owner",
    ):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.product.wrong-capsule-digest",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="capsule digest mismatch",
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest="c" * 64,
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover.product.required",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=observer,
                state="RECOVERY_REQUIRED",
                reason="owner unavailable",
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None and owner.resource_digest == _RESOURCE_DIGEST
    assert owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    assert store.get_head().recovery_only

    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover.product.complete",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=observer,
                state="FAILED",
                reason="reconciliation complete",
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    next_start = start.model_copy(update={"command_id": "command.next", "target_generation": 1})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.next",
            runtime_id="runtime.test",
            expected_revision=5,
            operation=RegisterCommand(command=next_start),
        )
    )
    next_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=2, owner_token="b" * 64
    )
    with pytest.raises(RuntimeControlStoreConflict, match="does not match the recovery fence"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.claim.next.mismatch",
                runtime_id="runtime.test",
                expected_revision=6,
                operation=ClaimStart(
                    command_id=next_start.command_id,
                    owner_identity=next_identity,
                    process_identity=observer,
                    resource_digest="c" * 64,
                    provider_recovery_capsule_digest="e" * 64,
                    execution_basis="FIXED_FAKE_V1",
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.next",
            runtime_id="runtime.test",
            expected_revision=6,
            operation=ClaimStart(
                command_id=next_start.command_id,
                owner_identity=next_identity,
                process_identity=observer,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest="d" * 64,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None and owner.identity == next_identity
    assert owner.resource_digest == _RESOURCE_DIGEST
    assert owner.provider_recovery_capsule_digest == "d" * 64
    assert not store.get_head().recovery_only
    saved_command = store.get_command("command.start")
    saved_owner = store.get_head().owner
    assert saved_command is not None and saved_command.outcome == "SUCCEEDED"
    assert saved_owner is not None and saved_owner.identity == next_identity
    first_owner = store.get_owner_revision(1, 1)
    completed_recovery = store.get_owner_revision(1, 4)
    assert first_owner is not None and first_owner.resource_digest == _RESOURCE_DIGEST
    assert first_owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    assert completed_recovery is not None
    assert completed_recovery.resource_digest == _RESOURCE_DIGEST
    assert completed_recovery.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    first_generation_history = [store.get_owner_revision(1, revision) for revision in range(1, 5)]
    assert [owner.state for owner in first_generation_history if owner is not None] == [
        "STARTING",
        "RUNNING",
        "RECOVERY_REQUIRED",
        "FAILED",
    ]
    assert all(
        owner is not None and owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
        for owner in first_generation_history
    )
    old_command = store.get_command_revision("command.start", 1)
    assert old_command is not None and old_command.outcome == "PENDING"
    with sqlite3.connect(tmp_path / "product.sqlite") as db:
        stored_request_row = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id=?",
            ("write.recover.product.complete",),
        ).fetchone()
        assert stored_request_row is not None
        stored_request = stored_request_row[0]
    tampered_requests = (
        stored_request.replace(_CAPSULE_DIGEST, "e" * 64),
        stored_request.replace(f',"provider_recovery_capsule_digest":"{_CAPSULE_DIGEST}"', ""),
    )
    for tampered_request in tampered_requests:
        assert tampered_request != stored_request
        with sqlite3.connect(tmp_path / "product.sqlite") as db:
            db.execute(
                "UPDATE write_receipts SET request_json=? WHERE write_id=?",
                (tampered_request, "write.recover.product.complete"),
            )
        with pytest.raises(StorageCorruptionError):
            store.get_owner_revision(1, 4)
        with pytest.raises(StorageCorruptionError):
            store.get_receipt("write.recover.product.complete")


def test_codex_process_bound_basis_requires_and_retains_exact_capsule_digest(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "process-bound.sqlite",
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    start = command().model_copy(update={"execution_basis": "CODEX_PROCESS_BOUND_V1"})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.process-bound",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=start),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    with pytest.raises(ValidationError, match="requires a recovery capsule digest"):
        ClaimStart(
            command_id=start.command_id,
            owner_identity=identity,
            process_identity=process,
            resource_digest=_RESOURCE_DIGEST,
            execution_basis="CODEX_PROCESS_BOUND_V1",
        )

    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.process-bound",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id=start.command_id,
                owner_identity=identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="CODEX_PROCESS_BOUND_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None
    assert owner.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready.process-bound",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id=start.command_id, owner_identity=identity),
        )
    )
    observer = LocalProcessIdentity(
        boot_id="fedcba98-7654-3210-fedc-ba9876543210", pid=9, start_time_ticks=2
    )

    with pytest.raises(RuntimeControlStoreConflict, match="execution basis"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.process-bound.wrong-basis",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="basis mismatch",
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                    execution_basis="FIXED_FAKE_V1",
                ),
            )
        )
    with pytest.raises(RuntimeControlStoreConflict, match="capsule digest"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.process-bound.wrong-capsule",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="RECOVERY_REQUIRED",
                    reason="capsule mismatch",
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest="c" * 64,
                    execution_basis="CODEX_PROCESS_BOUND_V1",
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover.process-bound",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=observer,
                state="FAILED",
                reason="reconciled",
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="CODEX_PROCESS_BOUND_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None and owner.execution_basis == "CODEX_PROCESS_BOUND_V1"
    assert owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST


def test_systemd_test_basis_register_claim_ready_and_reopen_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "systemd-test.sqlite"
    store = SQLiteRuntimeControlStore(
        path,
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    start = command().model_copy(update={"execution_basis": "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.systemd-test",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=start),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    missing_capsule_claim = ClaimStart.model_construct(
        command_id=start.command_id,
        owner_identity=identity,
        process_identity=process,
        resource_digest=_RESOURCE_DIGEST,
        provider_recovery_capsule_digest=None,
        execution_basis="CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
    )
    invalid_request = RuntimeControlWriteRequest.model_construct(
        write_id="write.claim.systemd-test.missing-capsule",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=missing_capsule_claim,
    )
    with monkeypatch.context() as reducer_only:
        reducer_only.setattr(
            runtime_control_module, "validate_runtime_control_request", lambda request: request
        )
        with pytest.raises(RuntimeControlStoreConflict, match="requires a recovery capsule digest"):
            store.apply(invalid_request)
    with pytest.raises(RuntimeControlStoreConflict, match="does not match its command"):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.claim.systemd-test.wrong-basis",
                runtime_id="runtime.test",
                expected_revision=1,
                operation=ClaimStart(
                    command_id=start.command_id,
                    owner_identity=identity,
                    process_identity=process,
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                    execution_basis="CODEX_PROCESS_BOUND_V1",
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.systemd-test",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id=start.command_id,
                owner_identity=identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1",
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready.systemd-test",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id=start.command_id, owner_identity=identity),
        )
    )

    reopened = SQLiteRuntimeControlStore(
        path,
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    head = reopened.get_head()
    owner = head.owner
    assert owner is not None and owner.state == "RUNNING"
    assert owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
    assert owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    command_record = reopened.get_command(start.command_id)
    assert command_record is not None and command_record.outcome == "SUCCEEDED"
    assert command_record.command.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"


@pytest.mark.parametrize(
    "execution_basis",
    ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"),
)
def test_process_bound_contracts_require_capsule_digest(
    execution_basis: Literal["CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"],
) -> None:
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    with pytest.raises(ValidationError, match="requires a recovery capsule digest"):
        ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=process,
            resource_digest=_RESOURCE_DIGEST,
            execution_basis=execution_basis,
        )
    with pytest.raises(ValidationError, match="requires a recovery capsule digest"):
        RecoverAbandoned(
            expected_owner_identity=identity,
            observer_process=process.model_copy(update={"pid": 9}),
            state="RECOVERY_REQUIRED",
            reason="capsule digest is required",
            resource_digest=_RESOURCE_DIGEST,
            execution_basis=execution_basis,
        )


def test_absent_capsule_digest_keeps_owner_and_request_json_bytes(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    assert command().model_dump_json() == (
        '{"schema_version":1,"command_id":"command.start",'
        '"runtime_id":"runtime.test","actor_ref":"actor.test",'
        '"operation":"START","target_generation":0,'
        '"requested_at":"2026-10-25T00:00:00Z",'
        '"deadline":"2026-10-25T00:01:00Z"}'
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    observer = process.model_copy(update={"pid": 9})
    for mode in _MODES:
        resource_digest = _RESOURCE_DIGEST if mode == "PRODUCT_DISPATCH" else None
        claim = ClaimStart(
            command_id="command.start",
            owner_identity=identity,
            process_identity=process,
            resource_digest=resource_digest,
        )
        expected_claim = (
            '{"schema_version":1,"operation":"CLAIM_START","command_id":"command.start",'
            '"owner_identity":{"schema_version":1,"runtime_id":"runtime.test",'
            '"generation":1,"owner_token":"' + "a" * 64 + '"},'
            '"process_identity":{"schema_version":1,"boot_id":'
            '"01234567-89ab-cdef-0123-456789abcdef","pid":8,"start_time_ticks":1}'
            + (',"resource_digest":"' + _RESOURCE_DIGEST + '"' if resource_digest else "")
            + "}"
        )
        assert claim.model_dump_json() == expected_claim

        recovery = RecoverAbandoned(
            expected_owner_identity=identity,
            observer_process=observer,
            state="FAILED",
            reason="done",
            resource_digest=resource_digest,
        )
        expected_recovery = (
            '{"schema_version":1,"operation":"RECOVER_ABANDONED",'
            '"expected_owner_identity":{"schema_version":1,"runtime_id":"runtime.test",'
            '"generation":1,"owner_token":"' + "a" * 64 + '"},'
            '"observer_process":{"schema_version":1,"boot_id":'
            '"01234567-89ab-cdef-0123-456789abcdef","pid":9,"start_time_ticks":1},'
            '"state":"FAILED","reason":"done"'
            + (',"resource_digest":"' + _RESOURCE_DIGEST + '"' if resource_digest else "")
            + "}"
        )
        assert recovery.model_dump_json() == expected_recovery

        owner = RuntimeOwnerRecord(
            identity=identity,
            process=process,
            state="STARTING",
            created_at=now,
            updated_at=now,
            resource_digest=resource_digest,
        )
        expected_owner = (
            '{"schema_version":1,"identity":{"schema_version":1,"runtime_id":"runtime.test",'
            '"generation":1,"owner_token":"' + "a" * 64 + '"},'
            '"process":{"schema_version":1,"boot_id":'
            '"01234567-89ab-cdef-0123-456789abcdef","pid":8,"start_time_ticks":1},'
            '"state":"STARTING","created_at":"2026-10-25T00:00:00Z",'
            '"updated_at":"2026-10-25T00:00:00Z","finished_at":null,"reason":null'
            + (',"resource_digest":"' + _RESOURCE_DIGEST + '"' if resource_digest else "")
            + "}"
        )
        assert owner.model_dump_json() == expected_owner


def test_product_capsule_digest_is_rejected_when_owner_has_none(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "product.sqlite",
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    start = command().model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.no-capsule",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=start),
        )
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.no-capsule",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id=start.command_id,
                owner_identity=identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready.no-capsule",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id=start.command_id, owner_identity=identity),
        )
    )
    observer = process.model_copy(update={"pid": 9})
    with pytest.raises(
        RuntimeControlStoreConflict,
        match="provider recovery capsule digest does not match the abandoned owner",
    ):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.unexpected-capsule",
                runtime_id="runtime.test",
                expected_revision=3,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=observer,
                    state="FAILED",
                    reason="unexpected capsule digest",
                    resource_digest=_RESOURCE_DIGEST,
                    provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                    execution_basis="FIXED_FAKE_V1",
                ),
            )
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover.no-capsule",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=observer,
                state="FAILED",
                reason="owner had no retained capsule",
                resource_digest=_RESOURCE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    owner = store.get_head().owner
    assert owner is not None and owner.provider_recovery_capsule_digest is None
    with sqlite3.connect(tmp_path / "product.sqlite") as db:
        request_row = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id=?",
            ("write.recover.no-capsule",),
        ).fetchone()
    assert request_row is not None
    request_values = json.loads(request_row[0])
    request_values["operation"]["provider_recovery_capsule_digest"] = _CAPSULE_DIGEST
    tampered_request = SQLiteRuntimeControlStore._canonical(
        RuntimeControlWriteRequest.model_validate(request_values)
    )
    with sqlite3.connect(tmp_path / "product.sqlite") as db:
        db.execute(
            "UPDATE write_receipts SET request_json=? WHERE write_id=?",
            (tampered_request, "write.recover.no-capsule"),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_owner_revision(1, 3)
    with pytest.raises(StorageCorruptionError):
        store.get_receipt("write.recover.no-capsule")


def test_non_product_modes_reject_capsule_digest(tmp_path: Path) -> None:
    for mode in ("EMPTY_OWNER_ONLY", "FIXTURE_DISPATCH"):
        store = SQLiteRuntimeControlStore(tmp_path / f"{mode}.sqlite", "runtime.test", mode=mode)
        identity = RuntimeOwnerIdentity(
            runtime_id="runtime.test", generation=1, owner_token="a" * 64
        )
        process = LocalProcessIdentity(
            boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
        )
        with pytest.raises(RuntimeControlStoreConflict, match="reserved for Product Runtime"):
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.claim.{mode.lower()}",
                    runtime_id="runtime.test",
                    expected_revision=0,
                    operation=ClaimStart(
                        command_id="command.start",
                        owner_identity=identity,
                        process_identity=process,
                        provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                    ),
                )
            )
        with pytest.raises(RuntimeControlStoreConflict, match="reserved for Product Runtime"):
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.claim.process-bound.{mode.lower()}",
                    runtime_id="runtime.test",
                    expected_revision=0,
                    operation=ClaimStart(
                        command_id="command.start",
                        owner_identity=identity,
                        process_identity=process,
                        provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                        execution_basis="CODEX_PROCESS_BOUND_V1",
                    ),
                )
            )
        with pytest.raises(RuntimeControlStoreConflict, match="reserved for Product Runtime"):
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.recover.{mode.lower()}",
                    runtime_id="runtime.test",
                    expected_revision=0,
                    operation=RecoverAbandoned(
                        expected_owner_identity=identity,
                        observer_process=process.model_copy(update={"pid": 9}),
                        state="FAILED",
                        reason="unsupported mode digest",
                        provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                    ),
                )
            )
        with pytest.raises(RuntimeControlStoreConflict, match="reserved for Product Runtime"):
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.recover.process-bound.{mode.lower()}",
                    runtime_id="runtime.test",
                    expected_revision=0,
                    operation=RecoverAbandoned(
                        expected_owner_identity=identity,
                        observer_process=process.model_copy(update={"pid": 9}),
                        state="FAILED",
                        reason="unsupported mode basis",
                        provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                        execution_basis="CODEX_PROCESS_BOUND_V1",
                    ),
                )
            )


def test_product_capsule_digest_survives_failure_stop_and_new_generation(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "product.sqlite",
        "runtime.test",
        mode="PRODUCT_DISPATCH",
        clock=lambda: now,
    )
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=8, start_time_ticks=1
    )
    first = command().model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.first",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=first),
        )
    )
    first_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=1, owner_token="a" * 64
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.first",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id=first.command_id,
                owner_identity=first_identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=_CAPSULE_DIGEST,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.fail.first",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=FailStart(
                command_id=first.command_id,
                owner_identity=first_identity,
                reason="startup failed",
            ),
        )
    )
    first_owner = store.get_owner_revision(1, 2)
    assert (
        first_owner is not None and first_owner.provider_recovery_capsule_digest == _CAPSULE_DIGEST
    )

    second = first.model_copy(update={"command_id": "command.second", "target_generation": 1})
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.second",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RegisterCommand(command=second),
        )
    )
    second_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=2, owner_token="c" * 64
    )
    second_digest = "d" * 64
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.second",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=ClaimStart(
                command_id=second.command_id,
                owner_identity=second_identity,
                process_identity=process,
                resource_digest=_RESOURCE_DIGEST,
                provider_recovery_capsule_digest=second_digest,
                execution_basis="FIXED_FAKE_V1",
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready.second",
            runtime_id="runtime.test",
            expected_revision=5,
            operation=Ready(command_id=second.command_id, owner_identity=second_identity),
        )
    )
    stop = first.model_copy(
        update={
            "command_id": "command.stop",
            "operation": "STOP",
            "target_generation": 2,
            "execution_basis": None,
        }
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.stop",
            runtime_id="runtime.test",
            expected_revision=6,
            operation=RegisterCommand(command=stop),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.begin.stop",
            runtime_id="runtime.test",
            expected_revision=7,
            operation=BeginStop(command_id=stop.command_id, owner_identity=second_identity),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.confirm.stop",
            runtime_id="runtime.test",
            expected_revision=8,
            operation=ConfirmStop(command_id=stop.command_id, owner_identity=second_identity),
        )
    )
    second_owners = [store.get_owner_revision(2, revision) for revision in range(1, 5)]
    assert all(
        owner is not None and owner.provider_recovery_capsule_digest == second_digest
        for owner in second_owners
    )


def test_stop_can_be_confirmed_after_deadline_when_begin_stop_was_eligible(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="b" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.start",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )
    stop = RuntimeCommand(
        command_id="command.stop",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="STOP",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(seconds=60),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.stop",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RegisterCommand(command=stop),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.begin.stop",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=BeginStop(command_id="command.stop", owner_identity=identity),
        )
    )
    later = now + timedelta(seconds=61)
    store._clock = lambda: later
    confirmed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.confirm.stop",
            runtime_id="runtime.test",
            expected_revision=5,
            operation=ConfirmStop(command_id="command.stop", owner_identity=identity),
        )
    )

    assert len(confirmed.command_refs) == 1 and confirmed.owner_ref is not None
    saved_command = store.get_command("command.stop")
    saved_owner = store.get_head().owner
    assert saved_command is not None and saved_command.outcome == "SUCCEEDED"
    assert saved_owner is not None and saved_owner.state == "STOPPED"


def test_fail_start_remains_valid_after_deadline_for_live_starting_owner(tmp_path: Path) -> None:
    now = [datetime(2026, 10, 25, tzinfo=UTC)]
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now[0]
    )
    expiring = command().model_copy(update={"deadline": now[0] + timedelta(seconds=1)})
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="9" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=expiring),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=12, start_time_ticks=1
                ),
            ),
        )
    )
    now[0] += timedelta(seconds=2)
    failed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.fail-late",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=FailStart(
                command_id="command.start", owner_identity=identity, reason="startup failed"
            ),
        )
    )

    assert failed.command_refs and failed.owner_ref is not None
    saved_command = store.get_command("command.start")
    saved_owner = store.get_head().owner
    assert saved_command is not None and saved_command.outcome == "FAILED"
    assert saved_owner is not None and saved_owner.state == "FAILED"


def test_abandoned_recovery_clears_prior_owner_acknowledgment_from_unknown_command(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="a" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=13, start_time_ticks=1
    )
    observer = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=14, start_time_ticks=1
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start", owner_identity=identity, process_identity=process
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recovery-required",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=RequireRecovery(owner_identity=identity, reason="owner lost"),
        )
    )
    prior = store.get_command("command.start")
    assert prior is not None and prior.outcome == "UNKNOWN" and prior.acknowledged_by == identity
    recovered = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover-abandoned",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=observer,
                state="RECOVERY_REQUIRED",
                reason="observer cannot confirm startup",
            ),
        )
    )

    current = store.get_command("command.start")
    history = store.get_command_revision("command.start", 3)
    assert recovered.command_refs
    assert current is not None and current.outcome == "UNKNOWN"
    assert current.acknowledged_by is None and current.runtime_state is None
    assert history is not None and history.acknowledged_by == identity


def test_terminal_abandoned_recovery_allows_only_a_later_generation(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="c" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    recovered = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.recover",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=RecoverAbandoned(
                expected_owner_identity=identity,
                observer_process=LocalProcessIdentity(
                    boot_id="fedcba98-7654-3210-fedc-ba9876543210", pid=11, start_time_ticks=2
                ),
                state="STOPPED",
                reason="empty owner reconciled",
            ),
        )
    )

    assert recovered.owner_ref is not None and len(recovered.command_refs) == 1
    saved_owner = store.get_head().owner
    old_command = store.get_command("command.start")
    assert saved_owner is not None and saved_owner.state == "STOPPED"
    assert old_command is not None and old_command.outcome == "UNKNOWN"
    next_command = RuntimeCommand(
        command_id="command.next",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="START",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(seconds=60),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.next",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RegisterCommand(command=next_command),
        )
    )
    next_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=2, owner_token="d" * 64
    )
    bad_identity = RuntimeOwnerIdentity(
        runtime_id="runtime.test", generation=2, owner_token=identity.owner_token
    )
    bad_claim = RuntimeControlWriteRequest(
        write_id="write.claim.next",
        runtime_id="runtime.test",
        expected_revision=4,
        operation=ClaimStart(
            command_id="command.next",
            owner_identity=bad_identity,
            process_identity=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=12, start_time_ticks=3
            ),
        ),
    )
    with pytest.raises(RuntimeControlStoreConflict):
        store.apply(bad_claim)
    claimed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim.next",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=ClaimStart(
                command_id="command.next",
                owner_identity=next_identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=12, start_time_ticks=3
                ),
            ),
        )
    )

    assert claimed.owner_ref is not None
    assert claimed.owner_ref.entity_id == "generation.2"
    assert store.get_head().recovery_only is False


def test_fail_start_and_explicit_command_rejection_close_only_their_bindings(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="f" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.start",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    failed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.fail-start",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=FailStart(
                command_id="command.start", owner_identity=identity, reason="process exited"
            ),
        )
    )
    reject_cmd = RuntimeCommand(
        command_id="command.reject",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="START",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(seconds=60),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.reject",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RegisterCommand(command=reject_cmd),
        )
    )
    rejected = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.reject",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=RejectCommand(command_id="command.reject", reason="policy denied"),
        )
    )

    assert failed.owner_ref is not None and failed.command_refs
    terminal = store.get_head().owner
    failed_command = store.get_command("command.start")
    rejected_command = store.get_command("command.reject")
    assert terminal is not None and terminal.state == "FAILED"
    assert failed_command is not None and failed_command.outcome == "FAILED"
    assert rejected.command_refs
    assert rejected_command is not None and rejected_command.outcome == "REJECTED"


def test_canonical_request_storage_uses_ascii_escapes_for_unicode_reason(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.reject",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=RejectCommand(command_id="command.start", reason="policy denied: \u03bb"),
        )
    )
    db = sqlite3.connect(path)
    try:
        request = db.execute(
            "SELECT request_json FROM write_receipts WHERE write_id='write.reject'"
        ).fetchone()[0]
    finally:
        db.close()

    encoded = request.encode("ascii")
    assert b"\\u03bb" in encoded


def test_clock_rollback_and_changed_write_identity_do_not_mutate(tmp_path: Path) -> None:
    now = [datetime(2026, 10, 25, tzinfo=UTC)]
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: now[0]
    )
    first = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )
    store.apply(first)
    changed = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=RegisterCommand(
            command=RuntimeCommand(
                command_id="command.changed",
                runtime_id="runtime.test",
                actor_ref="actor.test",
                operation="START",
                target_generation=0,
                requested_at=now[0],
                deadline=now[0] + timedelta(seconds=60),
            )
        ),
    )
    with pytest.raises(RuntimeControlStoreConflict):
        store.apply(changed)
    now[0] -= timedelta(seconds=1)
    later_write = RuntimeControlWriteRequest(
        write_id="write.reject",
        runtime_id="runtime.test",
        expected_revision=1,
        operation=RejectCommand(command_id="command.start", reason="denied"),
    )

    with pytest.raises(RuntimeControlStoreConflict):
        store.apply(later_write)

    assert store.get_head().revision == 1
    assert store.get_receipt("write.reject") is None


def test_busy_database_is_reported_as_unavailable_with_cause(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", timeout=0.02)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    request = RuntimeControlWriteRequest(
        write_id="write.register",
        runtime_id="runtime.test",
        expected_revision=0,
        operation=RegisterCommand(command=command()),
    )
    try:
        with pytest.raises(StorageUnavailable) as error:
            store.apply(request)
    finally:
        blocker.rollback()
        blocker.close()
    assert isinstance(error.value.__cause__, sqlite3.OperationalError)


def test_full_database_is_reported_as_unavailable_with_cause(tmp_path: Path) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test")
    with store._connection() as db:
        page_count = db.execute("PRAGMA page_count").fetchone()[0]
    original_connection = store._connection

    @contextmanager
    def full_connection(*, validate: bool = True) -> Iterator[sqlite3.Connection]:
        with original_connection(validate=validate) as db:
            db.execute(f"PRAGMA max_page_count={page_count}")
            yield db

    store._connection = full_connection  # type: ignore[method-assign]
    error = None
    for index in range(300):
        now = datetime(2026, 10, 25, tzinfo=UTC)
        cmd = RuntimeCommand(
            command_id=f"command.full.{index}",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        request = RuntimeControlWriteRequest(
            write_id=f"write.full.{index}",
            runtime_id="runtime.test",
            expected_revision=store.get_head().revision,
            operation=RegisterCommand(command=cmd),
        )
        try:
            store.apply(request)
        except StorageUnavailable as caught:
            error = caught
            break
    assert error is not None

    assert isinstance(error.__cause__, sqlite3.OperationalError)
    assert error.__cause__.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL


def test_corrupt_oversized_payload_is_rejected_from_metadata_before_decode(
    tmp_path: Path,
) -> None:
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(
        path, "runtime.test", clock=lambda: datetime(2026, 10, 25, tzinfo=UTC)
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute(
            "UPDATE command_revisions SET payload=? WHERE command_id='command.start'",
            ("x" * 65537,),
        )
        db.commit()
    finally:
        db.close()

    with pytest.raises(StorageCorruptionError):
        store.get_command("command.start")


def test_owner_chain_capacity_and_global_revision_overflow_fail_closed(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "runtime.sqlite"
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="8" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )
    revision = 3
    for index in range(30):
        store.apply(
            RuntimeControlWriteRequest(
                write_id=f"write.recover.{index}",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=RequireRecovery(owner_identity=identity, reason=f"reconcile {index}"),
            )
        )
        revision += 1
    before = store.get_head().revision
    with pytest.raises(StorageUnavailable):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.recover.exhausted",
                runtime_id="runtime.test",
                expected_revision=before,
                operation=RequireRecovery(owner_identity=identity, reason="exhausted"),
            )
        )
    assert store.get_head().revision == before

    db = sqlite3.connect(path)
    try:
        db.execute("UPDATE control_head SET revision=? WHERE singleton=1", (2**63 - 1,))
        db.commit()
    finally:
        db.close()
    with pytest.raises(StorageUnavailable):
        store.apply(
            RuntimeControlWriteRequest(
                write_id="write.overflow",
                runtime_id="runtime.test",
                expected_revision=2**63 - 1,
                operation=RequireRecovery(owner_identity=identity, reason="overflow"),
            )
        )


def test_expire_bound_stop_requires_exact_owner_and_preserves_late_confirmation(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    current = [now]
    store = SQLiteRuntimeControlStore(
        tmp_path / "runtime.sqlite", "runtime.test", clock=lambda: current[0]
    )
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="9" * 64)
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.start",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.claim",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=10, start_time_ticks=1
                ),
            ),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.ready",
            runtime_id="runtime.test",
            expected_revision=2,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )
    stop = RuntimeCommand(
        command_id="command.stop",
        runtime_id="runtime.test",
        actor_ref="actor.test",
        operation="STOP",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(seconds=10),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.stop",
            runtime_id="runtime.test",
            expected_revision=3,
            operation=RegisterCommand(command=stop),
        )
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.begin-stop",
            runtime_id="runtime.test",
            expected_revision=4,
            operation=BeginStop(command_id="command.stop", owner_identity=identity),
        )
    )
    current[0] = now + timedelta(seconds=10)
    expired = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.expire",
            runtime_id="runtime.test",
            expected_revision=5,
            operation=ExpireCommand(command_id="command.stop", owner_identity=identity),
        )
    )
    current[0] = now + timedelta(seconds=20)
    confirmed = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.confirm-late",
            runtime_id="runtime.test",
            expected_revision=6,
            operation=ConfirmStop(command_id="command.stop", owner_identity=identity),
        )
    )

    assert expired.command_refs
    stopped_command = store.get_command("command.stop")
    assert stopped_command is not None and stopped_command.outcome == "SUCCEEDED"
    assert confirmed.owner_ref is not None


def test_concurrent_initialization_and_start_claim_have_one_winner(tmp_path: Path) -> None:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    path = tmp_path / "runtime.sqlite"
    barrier = Barrier(2)

    def initialize() -> SQLiteRuntimeControlStore:
        barrier.wait()
        return SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)

    with ThreadPoolExecutor(max_workers=2) as pool:
        stores = list(pool.map(lambda _: initialize(), range(2)))
    stores[0].apply(
        RuntimeControlWriteRequest(
            write_id="write.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    claim_barrier = Barrier(2)

    def claim(index: int) -> str:
        identity = RuntimeOwnerIdentity(
            runtime_id="runtime.test", generation=1, owner_token=str(index + 1) * 64
        )
        request = RuntimeControlWriteRequest(
            write_id=f"write.claim.{index}",
            runtime_id="runtime.test",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef",
                    pid=index + 20,
                    start_time_ticks=index,
                ),
            ),
        )
        claim_barrier.wait()
        try:
            stores[index].apply(request)
        except RuntimeControlStoreConflict:
            return "conflict"
        return "claimed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(claim, range(2)))

    assert sorted(outcomes) == ["claimed", "conflict"]
    assert stores[0].get_head().revision == 2
    assert stores[0].get_head().owner is not None


def _prepare_crash_request(
    path: Path, operation: str
) -> tuple[SQLiteRuntimeControlStore, RuntimeControlWriteRequest, int, str | None]:
    now = datetime(2026, 10, 25, tzinfo=UTC)
    store = SQLiteRuntimeControlStore(path, "runtime.test", clock=lambda: now)
    identity = RuntimeOwnerIdentity(runtime_id="runtime.test", generation=1, owner_token="e" * 64)
    revision = 0
    if operation == "REGISTER_COMMAND":
        request = RuntimeControlWriteRequest(
            write_id="crash.register",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
        return store, request, revision, None
    store.apply(
        RuntimeControlWriteRequest(
            write_id="seed.register.start",
            runtime_id="runtime.test",
            expected_revision=0,
            operation=RegisterCommand(command=command()),
        )
    )
    revision = 1
    if operation == "CLAIM_START":
        return (
            store,
            RuntimeControlWriteRequest(
                write_id="crash.claim",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=ClaimStart(
                    command_id="command.start",
                    owner_identity=identity,
                    process_identity=LocalProcessIdentity(
                        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=30, start_time_ticks=1
                    ),
                ),
            ),
            revision,
            "STARTING",
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="seed.claim",
            runtime_id="runtime.test",
            expected_revision=revision,
            operation=ClaimStart(
                command_id="command.start",
                owner_identity=identity,
                process_identity=LocalProcessIdentity(
                    boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=30, start_time_ticks=1
                ),
            ),
        )
    )
    revision = 2
    if operation == "BEGIN_STOP_STARTING":
        stop = RuntimeCommand(
            command_id="command.stop",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="STOP",
            target_generation=1,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        store.apply(
            RuntimeControlWriteRequest(
                write_id="seed.register.stop",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=RegisterCommand(command=stop),
            )
        )
        revision += 1
        return (
            store,
            RuntimeControlWriteRequest(
                write_id="crash.begin-stop-starting",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=BeginStop(command_id="command.stop", owner_identity=identity),
            ),
            revision,
            "STOPPING",
        )
    if operation == "READY":
        return (
            store,
            RuntimeControlWriteRequest(
                write_id="crash.ready",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=Ready(command_id="command.start", owner_identity=identity),
            ),
            revision,
            "RUNNING",
        )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="seed.ready",
            runtime_id="runtime.test",
            expected_revision=revision,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )
    revision = 3
    if operation in ("BEGIN_STOP", "CONFIRM_STOP", "RECOVER_ABANDONED"):
        stop = RuntimeCommand(
            command_id="command.stop",
            runtime_id="runtime.test",
            actor_ref="actor.test",
            operation="STOP",
            target_generation=1,
            requested_at=now,
            deadline=now + timedelta(seconds=60),
        )
        store.apply(
            RuntimeControlWriteRequest(
                write_id="seed.register.stop",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=RegisterCommand(command=stop),
            )
        )
        revision = 4
        if operation == "BEGIN_STOP":
            return (
                store,
                RuntimeControlWriteRequest(
                    write_id="crash.begin-stop",
                    runtime_id="runtime.test",
                    expected_revision=revision,
                    operation=BeginStop(command_id="command.stop", owner_identity=identity),
                ),
                revision,
                "STOPPING",
            )
        store.apply(
            RuntimeControlWriteRequest(
                write_id="seed.begin-stop",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=BeginStop(command_id="command.stop", owner_identity=identity),
            )
        )
        revision = 5
        if operation == "CONFIRM_STOP":
            return (
                store,
                RuntimeControlWriteRequest(
                    write_id="crash.confirm-stop",
                    runtime_id="runtime.test",
                    expected_revision=revision,
                    operation=ConfirmStop(command_id="command.stop", owner_identity=identity),
                ),
                revision,
                "STOPPED",
            )
        return (
            store,
            RuntimeControlWriteRequest(
                write_id="crash.recovery",
                runtime_id="runtime.test",
                expected_revision=revision,
                operation=RecoverAbandoned(
                    expected_owner_identity=identity,
                    observer_process=LocalProcessIdentity(
                        boot_id="fedcba98-7654-3210-fedc-ba9876543210", pid=31, start_time_ticks=2
                    ),
                    state="STOPPED",
                    reason="empty owner reconciled",
                ),
            ),
            revision,
            "STOPPED",
        )
    raise AssertionError("unsupported crash operation")


@pytest.mark.parametrize(
    "operation",
    [
        "REGISTER_COMMAND",
        "CLAIM_START",
        "READY",
        "BEGIN_STOP",
        "BEGIN_STOP_STARTING",
        "CONFIRM_STOP",
        "RECOVER_ABANDONED",
    ],
)
@pytest.mark.parametrize("phase,exit_code", [("before", 71), ("after", 72)])
def test_child_exit_at_commit_boundary_leaves_none_or_complete_receipt(
    tmp_path: Path, operation: str, phase: str, exit_code: int
) -> None:
    path = tmp_path / f"runtime-{operation}-{phase}.sqlite"
    store, request, revision, expected_state = _prepare_crash_request(path, operation)
    process = get_context("fork").Process(
        target=_crash_write, args=(str(path), request.model_dump_json(), phase)
    )
    process.start()
    process.join(timeout=10)

    if process.is_alive():
        process.kill()
        process.join()
    assert process.exitcode == exit_code
    reopened = SQLiteRuntimeControlStore(
        path, "runtime.test", clock=lambda: datetime(2026, 10, 25, tzinfo=UTC)
    )
    receipt = reopened.get_receipt(request.write_id)
    expected_committed = phase == "after"
    assert (receipt is not None) is expected_committed
    if expected_committed:
        assert reopened.apply(request) == receipt
        expected_command = operation == "REGISTER_COMMAND"
        assert not expected_command or len(receipt.command_refs) == 1
    else:
        receipt = reopened.apply(request)
    assert receipt is not None
    head = reopened.get_head()
    assert head.revision == revision + 1
    for reference in receipt.command_refs:
        assert reopened.get_command_revision(reference.entity_id, reference.revision) is not None
    if receipt.owner_ref is not None:
        generation = int(receipt.owner_ref.entity_id.removeprefix("generation."))
        assert reopened.get_owner_revision(generation, receipt.owner_ref.revision) is not None
    if expected_state is not None:
        state = expected_state
        if state == "None":
            assert head.owner is None
        else:
            assert head.owner is not None and head.owner.state == state
    if operation == "REGISTER_COMMAND":
        record = reopened.get_command("command.start")
        assert record is not None and record.outcome == "PENDING"
    elif operation == "CLAIM_START":
        assert head.owner is not None and head.owner.state == "STARTING"
        assert head.start_command is not None and head.start_command.outcome == "PENDING"
    elif operation == "READY":
        record = reopened.get_command("command.start")
        assert record is not None and record.outcome == "SUCCEEDED"
        assert head.start_command is None
    elif operation in ("BEGIN_STOP", "BEGIN_STOP_STARTING"):
        stop_record = reopened.get_command("command.stop")
        assert stop_record is not None and stop_record.outcome == "PENDING"
        assert head.stop_command is not None
        if operation == "BEGIN_STOP_STARTING":
            start_record = reopened.get_command("command.start")
            assert start_record is not None and start_record.outcome == "FAILED"
            assert len(receipt.command_refs) == 2
    elif operation == "CONFIRM_STOP":
        stop_record = reopened.get_command("command.stop")
        assert stop_record is not None and stop_record.outcome == "SUCCEEDED"
        assert head.stop_command is None
    elif operation == "RECOVER_ABANDONED":
        stop_record = reopened.get_command("command.stop")
        assert stop_record is not None and stop_record.outcome == "UNKNOWN"
        assert head.stop_command is None and head.recovery_only is True


def _state_before(operation: str) -> str:
    return {
        "CLAIM_START": "None",
        "READY": "STARTING",
        "BEGIN_STOP": "RUNNING",
        "BEGIN_STOP_STARTING": "STARTING",
        "CONFIRM_STOP": "STOPPING",
        "RECOVER_ABANDONED": "STOPPING",
    }[operation]
