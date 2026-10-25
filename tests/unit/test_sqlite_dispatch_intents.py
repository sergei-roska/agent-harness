from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.state.dispatch import (
    DispatchIntentConflict,
    DispatchIntentInvalidInput,
    DispatchIntentStoreFull,
    FixtureDispatchIntent,
    FixtureDispatchIntentCursor,
    FixtureDispatchIntentReceipt,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_dispatch_intents import (
    SQLiteFixtureDispatchIntentStore,
    _canonical,
)
from agent_harness.state.submissions import FixtureSubmissionReceipt


def _root(receipt: FixtureSubmissionReceipt) -> str:
    payload = json.dumps(
        {
            "mapping_version": 1,
            "runtime_id": receipt.runtime_id,
            "project_id": receipt.scope.project_id,
            "task_id": receipt.scope.task_id,
        },
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("ascii")
    return f"fixture-tasks-v1/{hashlib.sha256(payload).hexdigest()}"


def intent(
    intent_id: str = "intent.one",
    submission_id: str = "submission.one",
    project_id: str = "project.one",
    task_id: str = "task.one",
    run_id: str = "run.one",
    *,
    generation: int = 2,
) -> FixtureDispatchIntent:
    receipt = FixtureSubmissionReceipt(
        runtime_id="runtime.one",
        submission_id=submission_id,
        scope=RunScope(project_id=project_id, task_id=task_id, run_id=run_id),
        sequence=1,
        request_sha256="1" * 64,
        recorded_at=datetime(2026, 10, 25, 7, tzinfo=UTC),
    )
    return FixtureDispatchIntent(
        test_only=True,
        intent_id=intent_id,
        submission_receipt=receipt,
        owner_identity=RuntimeOwnerIdentity(
            runtime_id="runtime.one", generation=generation, owner_token="a" * 64
        ),
        control_revision=3,
        start_command_id="command.start",
        requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        spec_sha256="2" * 64,
        history_sha256="3" * 64,
        prepared_project_revision=1,
        snapshot_id="snapshot.one",
        relative_task_root=_root(receipt),
    )


def test_retains_original_complete_intent_and_redacts_only_summary(tmp_path: Path) -> None:
    store = SQLiteFixtureDispatchIntentStore(
        tmp_path / "intents.sqlite",
        "runtime.one",
        clock=lambda: datetime(2026, 10, 25, 9, tzinfo=UTC),
    )
    original = intent()
    stored = store.register(original)
    assert stored.intent == original
    assert stored.receipt.sequence == 1
    assert stored.receipt.intent_sha256 == original.intent_sha256
    assert store.get_intent("intent.one") == stored
    assert store.get_submission_intent("submission.one") == stored
    summary = store.list_intents().summaries[0]
    assert summary.owner_generation == 2
    assert not hasattr(summary, "owner_identity")
    assert "owner_token" not in summary.model_dump_json()


def test_exact_replay_precedes_clock_uniqueness_and_capacity(tmp_path: Path) -> None:
    calls = 0
    moments = iter(
        (
            datetime(2026, 10, 25, 9, tzinfo=UTC),
            datetime(2026, 10, 25, 10, tzinfo=UTC),
            datetime(2026, 10, 25, 8, tzinfo=UTC),
        )
    )

    def clock() -> datetime:
        nonlocal calls
        calls += 1
        return next(moments)

    store = SQLiteFixtureDispatchIntentStore(tmp_path / "replay.sqlite", "runtime.one", clock=clock)
    original = intent()
    saved = store.register(original)
    assert calls == 1
    store.register(
        intent("intent.later", "submission.later", "project.later", "task.later", "run.later")
    )
    assert calls == 2
    assert store.register(original) == saved
    assert calls == 2
    with pytest.raises(DispatchIntentConflict):
        store.register(intent("intent.one", submission_id="submission.changed"))
    with pytest.raises(DispatchIntentConflict):
        store.register(intent("intent.other", submission_id="submission.other"))
    assert calls == 2


def test_clock_must_be_aware_and_monotonic_and_does_not_mutate(tmp_path: Path) -> None:
    times = iter((datetime(2026, 10, 25, 9, tzinfo=UTC), datetime(2026, 10, 25, 8, tzinfo=UTC)))
    store = SQLiteFixtureDispatchIntentStore(
        tmp_path / "clock.sqlite", "runtime.one", clock=lambda: next(times)
    )
    store.register(intent())
    before = store.list_intents().through_sequence
    with pytest.raises(StorageUnavailable):
        store.register(intent("intent.two", "submission.two", "project.two", "task.two", "run.two"))
    assert store.list_intents().through_sequence == before
    broken = SQLiteFixtureDispatchIntentStore(
        tmp_path / "bad-clock.sqlite", "runtime.one", clock=lambda: datetime(2026, 10, 25)
    )
    with pytest.raises(StorageUnavailable):
        broken.register(intent())
    assert broken.list_intents().through_sequence == 0


def test_escape_hatch_inputs_are_revalidated_before_file_access(tmp_path: Path) -> None:
    store = SQLiteFixtureDispatchIntentStore(tmp_path / "strict.sqlite", "runtime.one")
    before = store._path.read_bytes()
    escaped = intent().model_copy(update={"control_revision": True})
    with pytest.raises(DispatchIntentInvalidInput):
        store.register(escaped)
    with pytest.raises(DispatchIntentInvalidInput):
        store.get_intent("Bad ID")
    assert store._path.read_bytes() == before


@pytest.mark.parametrize("timeout", [True, 0, -1, 31, float("nan")])
def test_invalid_timeout_is_rejected_before_file_access(tmp_path: Path, timeout: object) -> None:
    path = tmp_path / "not-created.sqlite"
    with pytest.raises(DispatchIntentInvalidInput):
        SQLiteFixtureDispatchIntentStore(path, "runtime.one", timeout=timeout)  # type: ignore[arg-type]
    assert not path.exists()


def test_conflicts_scope_and_independent_scope(tmp_path: Path) -> None:
    store = SQLiteFixtureDispatchIntentStore(tmp_path / "unique.sqlite", "runtime.one")
    store.register(intent())
    with pytest.raises(DispatchIntentConflict):
        store.register(intent("intent.two", "submission.two", "project.one", "task.one", "run.two"))
    with pytest.raises(DispatchIntentConflict):
        store.register(
            intent("intent.three", "submission.one", "project.three", "task.three", "run.three")
        )
    independent = store.register(
        intent("intent.other", "submission.other", "project.other", "task.other", "run.other")
    )
    assert independent.receipt.sequence == 2


def test_pages_pin_watermark_and_bound_summaries(tmp_path: Path) -> None:
    store = SQLiteFixtureDispatchIntentStore(tmp_path / "pages.sqlite", "runtime.one")
    for number in range(1, 4):
        store.register(
            intent(
                f"intent.{number}",
                f"submission.{number}",
                f"project.{number}",
                f"task.{number}",
                f"run.{number}",
            )
        )
    first = store.list_intents(limit=2)
    assert [item.receipt.sequence for item in first.summaries] == [1, 2]
    assert first.through_sequence == 3
    assert first.next_cursor is not None
    assert first.next_cursor is not None
    store.register(intent("intent.4", "submission.4", "project.4", "task.4", "run.4"))
    tail = store.list_intents(limit=2, cursor=first.next_cursor)
    assert [item.receipt.sequence for item in tail.summaries] == [3]
    assert tail.through_sequence == 3
    assert tail.next_cursor is None
    with pytest.raises(DispatchIntentInvalidInput):
        store.list_intents(limit=True)
    with pytest.raises(DispatchIntentInvalidInput):
        store.list_intents(
            cursor=FixtureDispatchIntentCursor(
                runtime_id="runtime.one", after_sequence=0, through_sequence=5
            )
        )
    escaped = first.next_cursor.model_copy(update={"after_sequence": True})
    with pytest.raises(DispatchIntentInvalidInput):
        store.list_intents(cursor=escaped)
    escaped = first.next_cursor.model_copy(update={"after_sequence": True})
    with pytest.raises(DispatchIntentInvalidInput):
        store.list_intents(cursor=escaped)


def test_small_index_damage_cannot_create_false_absence(tmp_path: Path) -> None:
    path = tmp_path / "index.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    store.register(intent())
    db = sqlite3.connect(path)
    db.execute("UPDATE dispatch_intents SET intent_id='intent.hidden' WHERE sequence=1")
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.get_intent("intent.absent")


@pytest.mark.parametrize(
    ("statement", "error_type"),
    [
        ("DELETE FROM intent_head", StorageCorruptionError),
        (
            "UPDATE intent_metadata SET value='WRONG' WHERE key='mode'",
            UnsupportedStorageFormat,
        ),
        (
            "UPDATE dispatch_intents SET index_sha256="
            "CASE WHEN substr(index_sha256,1,1)='f' THEN '0' ELSE 'f' END "
            "|| substr(index_sha256,2) WHERE sequence=1",
            StorageCorruptionError,
        ),
    ],
)
def test_head_metadata_and_index_corruption_fail_closed(
    tmp_path: Path, statement: str, error_type: type[Exception]
) -> None:
    path = tmp_path / "corrupt.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    store.register(intent())
    db = sqlite3.connect(path)
    db.execute(statement)
    db.commit()
    db.close()
    with pytest.raises(error_type):
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")


@pytest.mark.parametrize(
    ("table_name", "old_literal", "new_literal"),
    [
        ("intent_metadata", "typeof(key)='text'", "typeof(key)='TEXT'"),
        ("intent_head", "typeof(singleton)='integer'", "typeof(singleton)='INTEGER'"),
        ("dispatch_intents", "typeof(intent_id)='text'", "typeof(intent_id)='TEXT'"),
    ],
)
def test_case_changed_check_literals_fail_closed_on_operation_and_reopen(
    tmp_path: Path, table_name: str, old_literal: str, new_literal: str
) -> None:
    path = tmp_path / f"changed-ddl-{table_name}.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    db = sqlite3.connect(path)
    db.execute("PRAGMA writable_schema=ON")
    db.execute(
        "UPDATE sqlite_master SET sql=replace(sql, ?, ?) WHERE type='table' AND name=?",
        (old_literal, new_literal, table_name),
    )
    assert db.execute("SELECT changes()").fetchone()[0] == 1
    db.execute("PRAGMA writable_schema=OFF")
    schema_version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute(f"PRAGMA schema_version={schema_version + 1}")
    db.commit()
    db.close()

    before = path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        store.register(intent())
    assert path.read_bytes() == before
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    assert path.read_bytes() == before


def test_schema_whitespace_normalization_remains_supported(tmp_path: Path) -> None:
    path = tmp_path / "whitespace-ddl.sqlite"
    SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    db = sqlite3.connect(path)
    db.execute("PRAGMA writable_schema=ON")
    db.execute(
        "UPDATE sqlite_master SET sql=replace(sql, ?, ?) WHERE type='table' AND name=?",
        (
            "intent_metadata (key TEXT PRIMARY KEY",
            "intent_metadata   (key TEXT PRIMARY KEY",
            "intent_metadata",
        ),
    )
    assert db.execute("SELECT changes()").fetchone()[0] == 1
    db.execute("PRAGMA writable_schema=OFF")
    schema_version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute(f"PRAGMA schema_version={schema_version + 1}")
    db.commit()
    db.close()

    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    assert store.register(intent()).receipt.sequence == 1


@pytest.mark.parametrize(
    ("column", "value"),
    [("receipt_json", "{}"), ("intent_json", '{ "control_revision":3}')],
)
def test_selected_receipt_and_noncanonical_payload_are_corruption(
    tmp_path: Path, column: str, value: str
) -> None:
    path = tmp_path / f"selected-{column}.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    store.register(intent())
    db = sqlite3.connect(path)
    db.execute(f"UPDATE dispatch_intents SET {column}=? WHERE sequence=1", (value,))
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.get_intent("intent.one")


def test_selected_payload_digest_disagreement_is_corruption(tmp_path: Path) -> None:
    path = tmp_path / "selected-digest.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    store.register(intent())
    changed = intent().model_copy(update={"snapshot_id": "snapshot.changed"})
    db = sqlite3.connect(path)
    db.execute("UPDATE dispatch_intents SET intent_json=? WHERE sequence=1", (_canonical(changed),))
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.get_intent("intent.one")


def test_selected_noncanonical_intent_and_mismatched_receipt_are_corruption(
    tmp_path: Path,
) -> None:
    path = tmp_path / "selected-canonical.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    saved = store.register(intent())
    db = sqlite3.connect(path)
    db.execute(
        "UPDATE dispatch_intents SET intent_json=? WHERE sequence=1",
        (_canonical(saved.intent).replace(",", ", "),),
    )
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.get_intent("intent.one")

    other_path = tmp_path / "selected-receipt-identity.sqlite"
    other_store = SQLiteFixtureDispatchIntentStore(other_path, "runtime.one")
    receipt = other_store.register(intent()).receipt.model_copy(update={"sequence": 2})
    db = sqlite3.connect(other_path)
    db.execute(
        "UPDATE dispatch_intents SET receipt_json=? WHERE sequence=1", (_canonical(receipt),)
    )
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        other_store.get_intent("intent.one")


def test_unselected_large_payload_is_not_decoded_selected_damage_is_corruption(
    tmp_path: Path,
) -> None:
    path = tmp_path / "payload.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    store.register(intent())
    store.register(intent("intent.two", "submission.two", "project.two", "task.two", "run.two"))
    db = sqlite3.connect(path)
    db.execute("PRAGMA ignore_check_constraints=ON")
    db.execute("UPDATE dispatch_intents SET intent_json=? WHERE sequence=2", ("{" + "x" * 70_000,))
    db.commit()
    db.close()
    assert store.get_intent("intent.one") is not None
    with pytest.raises(StorageCorruptionError):
        store.get_intent("intent.two")


@pytest.mark.parametrize("header", [(123, 1), (1096111181, 2), (1096111180, 1)])
def test_foreign_or_wrong_header_is_refused_unchanged(
    tmp_path: Path, header: tuple[int, int]
) -> None:
    path = tmp_path / f"header-{header[0]}-{header[1]}.sqlite"
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA application_id={header[0]}")
    db.execute(f"PRAGMA user_version={header[1]}")
    db.commit()
    db.close()
    before = path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    assert path.read_bytes() == before


@pytest.mark.parametrize("table_name", ["sqlitexforeign", "extra_table"])
def test_unexpected_schema_objects_are_refused_on_read_and_reopen(
    tmp_path: Path, table_name: str
) -> None:
    path = tmp_path / f"foreign-{table_name}.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE {table_name}(value TEXT)")
    db.commit()
    db.close()
    with pytest.raises(UnsupportedStorageFormat):
        store.list_intents()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")


def test_wrong_runtime_is_unsupported_and_busy_is_sanitized(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one", timeout=0.01)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(path, "runtime.other")
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable) as error:
            store.register(intent())
        assert "SQL" not in str(error.value) and "intent.one" not in str(error.value)
    finally:
        blocker.rollback()
        blocker.close()


def test_sqlite_full_is_sanitized_and_registration_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "full.sqlite"
    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    original_connect = sqlite3.connect

    class FullOnIntentInsert:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters: Any = ()) -> Any:
            if sql.startswith("INSERT INTO dispatch_intents"):
                raise sqlite3.OperationalError("database or disk is full")
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._connection, name)

    def connect_with_full_insert(
        database: str | Path,
        timeout: float = 5.0,
        detect_types: int = 0,
        isolation_level: str | None = "DEFERRED",
        check_same_thread: bool = True,
        cached_statements: int = 128,
        uri: bool = False,
    ) -> FullOnIntentInsert:
        connection = original_connect(
            database,
            timeout=timeout,
            detect_types=detect_types,
            isolation_level=isolation_level,  # type: ignore[arg-type]
            check_same_thread=check_same_thread,
            cached_statements=cached_statements,
            uri=uri,
        )
        return FullOnIntentInsert(connection)

    monkeypatch.setattr(sqlite3, "connect", connect_with_full_insert)
    with pytest.raises(StorageUnavailable) as error:
        store.register(intent())
    assert "SQL" not in str(error.value) and "intent.one" not in str(error.value)
    assert store.list_intents().through_sequence == 0


def test_store_full_precedes_clock_and_preserves_original_receipt(tmp_path: Path) -> None:
    path = tmp_path / "capacity.sqlite"
    calls = 0

    def clock() -> datetime:
        nonlocal calls
        calls += 1
        return datetime(2026, 10, 25, 9, tzinfo=UTC)

    store = SQLiteFixtureDispatchIntentStore(path, "runtime.one", clock=clock)
    saved = store.register(intent())
    db = sqlite3.connect(path)
    # Fill the bounded head with structurally valid index rows for replay precedence.
    for sequence in range(2, 1025):
        item = intent(
            f"intent.{sequence}",
            f"submission.{sequence}",
            f"project.{sequence}",
            f"task.{sequence}",
            f"run.{sequence}",
        )
        receipt = FixtureDispatchIntentReceipt(
            runtime_id="runtime.one",
            intent_id=item.intent_id,
            submission_id=item.submission_receipt.submission_id,
            scope=item.submission_receipt.scope,
            intent_sha256=item.intent_sha256,
            sequence=sequence,
            recorded_at=datetime(2026, 10, 25, 9, tzinfo=UTC),
        )
        index_digest = store._index_digest(sequence, item, receipt)
        db.execute(
            "INSERT INTO dispatch_intents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sequence,
                item.intent_id,
                receipt.submission_id,
                receipt.scope.project_id,
                receipt.scope.task_id,
                receipt.scope.run_id,
                item.owner_identity.generation,
                json.loads(_canonical(item))["requested_at"],
                json.loads(_canonical(receipt))["recorded_at"],
                item.spec_sha256,
                item.history_sha256,
                item.intent_sha256,
                _canonical(item),
                _canonical(receipt),
                index_digest,
            ),
        )
    db.execute("UPDATE intent_head SET sequence=1024")
    db.commit()
    db.close()
    assert store.register(intent()) == saved
    assert calls == 1
    with pytest.raises(DispatchIntentConflict):
        store.register(
            intent(
                "intent.scope-conflict", "submission.other", "project.one", "task.one", "run.other"
            )
        )
    assert calls == 1
    with pytest.raises(DispatchIntentStoreFull):
        store.register(intent("intent.new", "submission.new", "project.new", "task.new", "run.new"))
    assert calls == 1


@pytest.mark.parametrize(("phase", "exit_code"), [("init-before", 41), ("init-after", 42)])
def test_initialization_commit_process_exit_reopens_safely(
    tmp_path: Path, phase: str, exit_code: int
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    helper = Path(__file__).parents[1] / "dispatch_intent_process.py"
    result = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == exit_code
    reopened = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    assert reopened.list_intents().through_sequence == 0


@pytest.mark.parametrize(("phase", "exit_code"), [("register-before", 43), ("register-after", 44)])
def test_registration_commit_process_exit_reopens_as_none_or_original(
    tmp_path: Path, phase: str, exit_code: int
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    helper = Path(__file__).parents[1] / "dispatch_intent_process.py"
    result = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == exit_code
    reopened = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    stored = reopened.get_intent("intent.process")
    if phase == "register-before":
        assert stored is None
        assert (
            reopened.register(
                intent(
                    "intent.process",
                    "submission.process",
                    "project.process",
                    "task.process",
                    "run.process",
                )
            ).receipt.sequence
            == 1
        )
    else:
        assert stored is not None
        assert reopened.register(stored.intent) == stored


def _race_processes(
    tmp_path: Path, path: Path, mode: str, variants: tuple[str, str] | None = None
) -> list[subprocess.CompletedProcess[str]]:
    helper = Path(__file__).parents[1] / "dispatch_intent_process.py"
    gate = tmp_path / f"{mode}.gate"
    ready = (tmp_path / f"{mode}.one.ready", tmp_path / f"{mode}.two.ready")
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                str(helper),
                str(path),
                mode,
                str(gate),
                str(marker),
                *((variants[index],) if variants is not None else ()),
            ],
            cwd=Path(__file__).parents[2],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for index, marker in enumerate(ready)
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(marker.exists() for marker in ready):
            if time.monotonic() >= deadline:
                raise TimeoutError("intent workers did not reach the start gate")
            time.sleep(0.01)
        gate.touch()
        outputs = [process.communicate(timeout=20) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    return [
        subprocess.CompletedProcess(process.args, process.returncode, *output)
        for process, output in zip(processes, outputs, strict=True)
    ]


def test_concurrent_first_initialization_converges(tmp_path: Path) -> None:
    results = _race_processes(tmp_path, tmp_path / "race-init.sqlite", "race-init")
    assert [result.returncode for result in results] == [0, 0]
    assert [result.stdout.strip() for result in results] == ["ok", "ok"]


def test_concurrent_identical_registration_returns_one_original(tmp_path: Path) -> None:
    path = tmp_path / "race-register.sqlite"
    SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    results = _race_processes(tmp_path, path, "race-register")
    assert [result.returncode for result in results] == [0, 0]
    assert [result.stdout.strip() for result in results] == ["1", "1"]
    assert (
        SQLiteFixtureDispatchIntentStore(path, "runtime.one").list_intents().through_sequence == 1
    )


def test_concurrent_different_intents_cannot_claim_one_scope(tmp_path: Path) -> None:
    path = tmp_path / "race-scope.sqlite"
    SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    results = _race_processes(tmp_path, path, "race-scope", ("one", "two"))
    assert sorted(result.returncode for result in results) == [0, 9]
    assert sorted(result.stdout.strip() for result in results) == ["1", "conflict"]
    assert (
        SQLiteFixtureDispatchIntentStore(path, "runtime.one").list_intents().through_sequence == 1
    )


def test_import_does_not_load_executable_runtime_or_provider_modules() -> None:
    script = """
import sys
import agent_harness.state.dispatch
import agent_harness.state.sqlite_dispatch_intents
forbidden = (
    'agent_harness.core', 'agent_harness.providers', 'agent_harness.control_plane',
    'agent_harness.runtime', 'agent_harness.state.sqlite_runtime_control',
)
for prefix in forbidden:
    assert not any(name == prefix or name.startswith(prefix + '.') for name in sys.modules), prefix
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
