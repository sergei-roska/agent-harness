from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_dispatch_observations import make_observation, make_original

from agent_harness.state.dispatch_observations import (
    DispatchObservationConflict,
    DispatchObservationInvalidInput,
    DispatchObservationStoreFull,
    FixtureDispatchObservationCursor,
    FixtureDispatchObservationReceipt,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
    _canonical,
)

_NOW = datetime(2026, 10, 25, 9, tzinfo=UTC)


def store(path: Path, clock: Any = lambda: _NOW) -> SQLiteFixtureDispatchObservationStore:
    return SQLiteFixtureDispatchObservationStore(path, "runtime.observation", clock=clock)


def add(
    store_instance: SQLiteFixtureDispatchObservationStore,
    number: int,
    report_number: int | None = None,
) -> StoredFixtureDispatchObservation:
    original = make_original(
        intent_id=f"intent.{number}",
        submission_id=f"submission.{number}",
        project_id=f"project.{number}",
        task_id=f"task.{number}",
        run_id=f"run.{number}",
    )
    return store_instance.register(
        make_observation(
            original,
            observation_id=f"observation.{number if report_number is None else report_number}",
        )
    )


def test_persists_original_receipt_and_separate_observer_claim(tmp_path: Path) -> None:
    saved_store = store(tmp_path / "observations.sqlite")
    original = make_original()
    observation = make_observation(original)
    saved = saved_store.register(observation)
    assert saved.observation == observation
    assert saved.receipt.intent_receipt == original.receipt
    assert saved.receipt.observation_sha256 == observation.observation_sha256
    assert saved_store.get_observation("observation.one") == saved
    summary = saved_store.list_observations(intent_id="intent.observation").summaries[0]
    assert summary.observer_generation == 7
    assert summary.receipt.intent_receipt == original.receipt
    assert "owner_token" not in summary.model_dump_json()
    assert "original" not in summary.model_dump()


def test_exact_replay_precedes_context_clock_and_both_capacity_checks(tmp_path: Path) -> None:
    moments = iter((_NOW, _NOW.replace(hour=10), _NOW.replace(hour=8)))
    calls = 0

    def clock() -> datetime:
        nonlocal calls
        calls += 1
        return next(moments)

    saved_store = store(tmp_path / "replay.sqlite", clock)
    original = make_original()
    first = saved_store.register(make_observation(original, "observation.one"))
    assert calls == 1
    saved_store.register(make_observation(original, "observation.two"))
    assert calls == 2
    assert saved_store.register(first.observation) == first
    assert calls == 2
    changed = make_observation(make_original(intent_sequence=5), "observation.one")
    with pytest.raises(DispatchObservationConflict):
        saved_store.register(changed)
    assert calls == 2


def test_conflicting_original_contexts_cannot_be_aliased_by_new_report_ids(
    tmp_path: Path,
) -> None:
    saved_store = store(tmp_path / "bindings.sqlite")
    original = make_original()
    saved_store.register(make_observation(original, "observation.original"))
    variants = (
        make_original(intent_sequence=5),
        make_original(spec_digest="4" * 64),
        make_original(project_id="project.changed"),
        make_original(run_id="run.changed"),
        make_original(submission_id="submission.changed"),
        make_original(intent_id="intent.changed"),
    )
    for index, changed in enumerate(variants, start=1):
        with pytest.raises(DispatchObservationConflict):
            saved_store.register(make_observation(changed, f"observation.changed.{index}"))
    assert saved_store.list_observations().through_sequence == 1


def test_repeated_same_original_claims_are_allowed_until_per_intent_capacity(
    tmp_path: Path,
) -> None:
    clock_calls = 0

    def clock() -> datetime:
        nonlocal clock_calls
        clock_calls += 1
        return _NOW

    saved_store = store(tmp_path / "per-intent.sqlite", clock)
    original = make_original()
    for number in range(1, 65):
        saved_store.register(make_observation(original, f"observation.{number}"))
    assert saved_store.list_observations(intent_id="intent.observation").through_sequence == 64
    with pytest.raises(DispatchObservationStoreFull):
        saved_store.register(make_observation(original, "observation.65"))
    with pytest.raises(DispatchObservationConflict):
        saved_store.register(
            make_observation(make_original(intent_sequence=5), "observation.changed")
        )
    assert clock_calls == 64


def test_per_intent_capacity_corruption_is_detected_on_reopen(tmp_path: Path) -> None:
    path = tmp_path / "per-intent-corrupt.sqlite"
    saved_store = store(path)
    original = make_original()
    for number in range(1, 65):
        saved_store.register(make_observation(original, f"observation.{number}"))
    observation = make_observation(original, "observation.65")
    receipt = FixtureDispatchObservationReceipt(
        runtime_id="runtime.observation",
        observation_id=observation.observation_id,
        intent_receipt=original.receipt,
        observation_sha256=observation.observation_sha256,
        sequence=65,
        recorded_at=_NOW,
    )
    projection = saved_store._index_projection(65, observation, receipt)
    db = sqlite3.connect(path)
    db.execute(
        "INSERT INTO dispatch_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            65,
            observation.observation_id,
            original.intent.intent_id,
            original.receipt.submission_id,
            original.receipt.scope.project_id,
            original.receipt.scope.task_id,
            original.receipt.scope.run_id,
            original.receipt.intent_sha256,
            original.receipt.sequence,
            saved_store._datetime_json(original.receipt.recorded_at),
            observation.original_sha256,
            observation.observer_identity.generation,
            saved_store._datetime_json(observation.observed_at),
            observation.runner_observation.spec_digest,
            observation.runner_observation.status,
            observation.runner_observation.task_state,
            observation.runner_observation.task_storage_revision,
            observation.runner_observation.run_storage_revision,
            observation.observation_sha256,
            saved_store._datetime_json(_NOW),
            _canonical(observation),
            _canonical(receipt),
            saved_store._index_digest(projection),
        ),
    )
    db.execute("UPDATE observation_head SET sequence=65 WHERE singleton=1")
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store(path)


def test_global_capacity_allows_exact_replay_and_rejects_new_report_without_clock(
    tmp_path: Path,
) -> None:
    clock_calls = 0

    def clock() -> datetime:
        nonlocal clock_calls
        clock_calls += 1
        return _NOW

    saved_store = store(tmp_path / "global-capacity.sqlite", clock)
    first_original = make_original(
        intent_id="intent.capacity.1",
        submission_id="submission.capacity.1",
        project_id="project.capacity.1",
        task_id="task.capacity.1",
        run_id="run.capacity.1",
    )
    first = make_observation(first_original, "observation.capacity.1")
    saved_store.register(first)
    connection = sqlite3.connect(saved_store._path)
    try:
        for sequence in range(2, 1025):
            original = make_original(
                intent_id=f"intent.capacity.{sequence}",
                submission_id=f"submission.capacity.{sequence}",
                project_id=f"project.capacity.{sequence}",
                task_id=f"task.capacity.{sequence}",
                run_id=f"run.capacity.{sequence}",
            )
            observation = make_observation(original, f"observation.capacity.{sequence}")
            receipt = FixtureDispatchObservationReceipt(
                runtime_id="runtime.observation",
                observation_id=observation.observation_id,
                intent_receipt=original.receipt,
                observation_sha256=observation.observation_sha256,
                sequence=sequence,
                recorded_at=_NOW,
            )
            projection = saved_store._index_projection(sequence, observation, receipt)
            connection.execute(
                "INSERT INTO dispatch_observations VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sequence,
                    observation.observation_id,
                    original.intent.intent_id,
                    original.receipt.submission_id,
                    original.receipt.scope.project_id,
                    original.receipt.scope.task_id,
                    original.receipt.scope.run_id,
                    original.receipt.intent_sha256,
                    original.receipt.sequence,
                    saved_store._datetime_json(original.receipt.recorded_at),
                    observation.original_sha256,
                    observation.observer_identity.generation,
                    saved_store._datetime_json(observation.observed_at),
                    observation.runner_observation.spec_digest,
                    observation.runner_observation.status,
                    observation.runner_observation.task_state,
                    observation.runner_observation.task_storage_revision,
                    observation.runner_observation.run_storage_revision,
                    observation.observation_sha256,
                    saved_store._datetime_json(_NOW),
                    _canonical(observation),
                    _canonical(receipt),
                    saved_store._index_digest(projection),
                ),
            )
        connection.execute("UPDATE observation_head SET sequence=1024 WHERE singleton=1")
        connection.commit()
    finally:
        connection.close()
    assert saved_store.register(first).receipt.sequence == 1
    assert clock_calls == 1
    with pytest.raises(DispatchObservationStoreFull):
        saved_store.register(
            make_observation(
                make_original(
                    intent_id="intent.capacity.new",
                    submission_id="submission.capacity.new",
                    project_id="project.capacity.new",
                    task_id="task.capacity.new",
                    run_id="run.capacity.new",
                ),
                "observation.capacity.new",
            )
        )
    assert clock_calls == 1


def test_filtered_and_unfiltered_pages_pin_watermark_and_repeat_exact_filter(
    tmp_path: Path,
) -> None:
    saved_store = store(tmp_path / "pages.sqlite")
    first = add(saved_store, 1)
    add(saved_store, 2)
    add(saved_store, 1, report_number=3)
    page = saved_store.list_observations(intent_id="intent.1", limit=1)
    assert page.through_sequence == 3
    assert [item.receipt.sequence for item in page.summaries] == [1]
    assert page.next_cursor is not None and page.next_cursor.intent_id == "intent.1"
    add(saved_store, 1, report_number=4)
    tail = saved_store.list_observations(intent_id="intent.1", cursor=page.next_cursor)
    assert [item.receipt.sequence for item in tail.summaries] == [3]
    assert tail.through_sequence == 3 and tail.next_cursor is None
    with pytest.raises(DispatchObservationInvalidInput):
        saved_store.list_observations(cursor=page.next_cursor)
    with pytest.raises(DispatchObservationInvalidInput):
        saved_store.list_observations(
            intent_id="intent.2",
            cursor=FixtureDispatchObservationCursor(
                runtime_id="runtime.observation",
                intent_id="intent.1",
                after_sequence=0,
                through_sequence=3,
            ),
        )
    assert first.receipt.sequence == 1


def test_invalid_inputs_and_escape_hatch_cursor_are_rejected_before_io(tmp_path: Path) -> None:
    path = tmp_path / "no-file.sqlite"
    for timeout in (True, 0, -1, 31, float("nan")):
        with pytest.raises(DispatchObservationInvalidInput):
            SQLiteFixtureDispatchObservationStore(path, "runtime.observation", timeout=timeout)
    assert not path.exists()
    saved_store = store(tmp_path / "cursor.sqlite")
    add(saved_store, 1)
    page = saved_store.list_observations(limit=1)
    assert page.next_cursor is None
    escaped = FixtureDispatchObservationCursor.model_construct(
        runtime_id="runtime.observation",
        intent_id="intent.1",
        after_sequence=True,
        through_sequence=1,
    )
    with pytest.raises(DispatchObservationInvalidInput):
        saved_store.list_observations(intent_id="intent.1", cursor=escaped)
    with pytest.raises(DispatchObservationInvalidInput):
        saved_store.get_observation("Bad ID")


def test_escaped_nested_observation_is_strictly_revalidated_before_io() -> None:
    original = make_original()
    escaped_intent = original.intent.model_copy(update={"control_revision": True})
    escaped_original = original.model_copy(update={"intent": escaped_intent})
    escaped = make_observation().model_copy(
        update={"original": escaped_original, "control_revision": True}
    )
    uninitialized = object.__new__(SQLiteFixtureDispatchObservationStore)
    uninitialized._runtime_id = "runtime.observation"
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter("always")
        with pytest.raises(DispatchObservationInvalidInput):
            uninitialized.register(escaped)
    assert not captured


def test_small_index_damage_cannot_create_false_absence(tmp_path: Path) -> None:
    path = tmp_path / "damaged-index.sqlite"
    saved_store = store(path)
    add(saved_store, 1)
    db = sqlite3.connect(path)
    db.execute(
        "UPDATE dispatch_observations SET observation_id='observation.hidden' WHERE sequence=1"
    )
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        saved_store.get_observation("observation.absent")


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("observation_json", "{"),
        ("receipt_json", "{"),
        ("observation_json", "x" * 140_000),
        ("receipt_json", "x" * 9000),
    ],
)
def test_selected_malformed_or_oversized_payload_is_corruption(
    tmp_path: Path, column: str, value: str
) -> None:
    path = tmp_path / f"selected-{column}-{len(value)}.sqlite"
    saved_store = store(path)
    add(saved_store, 1)
    db = sqlite3.connect(path)
    db.execute("PRAGMA ignore_check_constraints=ON")
    db.execute(f"UPDATE dispatch_observations SET {column}=? WHERE sequence=1", (value,))
    db.commit()
    db.close()
    actions = (
        lambda: saved_store.get_observation("observation.1"),
        lambda: saved_store.register(make_observation(observation_id="observation.1")),
        saved_store.list_observations,
    )
    for action in actions:
        with pytest.raises(StorageCorruptionError):
            action()


@pytest.mark.parametrize("column", ["observation_json", "receipt_json"])
def test_unselected_malformed_and_oversized_payloads_are_not_materialized(
    tmp_path: Path, column: str
) -> None:
    path = tmp_path / f"unselected-{column}.sqlite"
    saved_store = store(path)
    add(saved_store, 1)
    add(saved_store, 2)
    db = sqlite3.connect(path)
    db.execute("PRAGMA ignore_check_constraints=ON")
    db.execute(
        f"UPDATE dispatch_observations SET {column}=? WHERE sequence=2",
        ("x" * 140_000,),
    )
    db.commit()
    db.close()
    assert saved_store.get_observation("observation.1") is not None
    with pytest.raises(StorageCorruptionError):
        saved_store.get_observation("observation.2")


@pytest.mark.parametrize(
    ("column", "path_parts", "value"),
    [
        ("observation_json", ("observed_at",), "2026-10-25T09:01:00Z"),
        ("receipt_json", ("recorded_at",), "2026-10-25T09:01:00Z"),
        ("receipt_json", ("sequence",), 2),
        ("receipt_json", ("observation_sha256",), "f" * 64),
        ("receipt_json", ("intent_receipt", "intent_id"), "intent.tampered"),
    ],
)
def test_selected_canonical_digest_and_receipt_tampering_is_corruption(
    tmp_path: Path, column: str, path_parts: tuple[str, ...], value: str
) -> None:
    path = tmp_path / f"tamper-{column}-{path_parts[-1]}.sqlite"
    saved_store = store(path)
    add(saved_store, 1)
    db = sqlite3.connect(path)
    row = db.execute(f"SELECT {column} FROM dispatch_observations WHERE sequence=1").fetchone()
    payload = json.loads(row[0])
    target = payload
    for part in path_parts[:-1]:
        target = target[part]
    target[path_parts[-1]] = value
    db.execute(
        f"UPDATE dispatch_observations SET {column}=? WHERE sequence=1",
        (json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True),),
    )
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        saved_store.get_observation("observation.1")


@pytest.mark.parametrize(
    ("statement", "error_type"),
    [
        ("DELETE FROM observation_head", StorageCorruptionError),
        (
            "UPDATE observation_metadata SET value='WRONG' WHERE key='mode'",
            UnsupportedStorageFormat,
        ),
        (
            "UPDATE dispatch_observations SET index_sha256=CASE "
            "WHEN substr(index_sha256,1,1)='f' THEN '0' ELSE 'f' END||substr(index_sha256,2) "
            "WHERE sequence=1",
            StorageCorruptionError,
        ),
    ],
)
def test_head_metadata_and_index_corruption_fail_closed(
    tmp_path: Path, statement: str, error_type: type[Exception]
) -> None:
    path = tmp_path / "corrupt.sqlite"
    saved_store = store(path)
    add(saved_store, 1)
    db = sqlite3.connect(path)
    db.execute(statement)
    db.commit()
    db.close()
    with pytest.raises(error_type):
        store(path)


@pytest.mark.parametrize("foreign_name", ["sqlitexforeign", "foreign_table"])
def test_foreign_objects_are_refused_on_read_and_reopen(tmp_path: Path, foreign_name: str) -> None:
    path = tmp_path / "foreign.sqlite"
    saved_store = store(path)
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE {foreign_name}(value TEXT)")
    db.commit()
    db.close()
    with pytest.raises(UnsupportedStorageFormat):
        saved_store.list_observations()
    with pytest.raises(UnsupportedStorageFormat):
        store(path)


@pytest.mark.parametrize("header", [(1234, 1), (1096111182, 2), (1096111181, 1)])
def test_foreign_or_wrong_headers_are_refused_without_mutation(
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
        store(path)
    assert path.read_bytes() == before


def test_check_constraint_literal_case_change_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "changed-check-literal.sqlite"
    store(path)
    db = sqlite3.connect(path)
    db.execute("PRAGMA writable_schema=ON")
    db.execute(
        "UPDATE sqlite_master SET sql=replace(sql, ?, ?) "
        "WHERE type='table' AND name='dispatch_observations'",
        ("'CLOSED'", "'closed'"),
    )
    schema_version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute(f"PRAGMA schema_version={schema_version + 1}")
    db.commit()
    db.close()
    with pytest.raises(UnsupportedStorageFormat):
        store(path)


def test_wrong_runtime_is_unsupported_and_busy_failure_is_sanitized(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    saved_store = store(path)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchObservationStore(path, "runtime.other")
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable) as error:
            saved_store.register(make_observation())
        assert "SQL" not in str(error.value) and "observation.one" not in str(error.value)
    finally:
        blocker.rollback()
        blocker.close()


def test_deterministic_full_failure_is_sanitized_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "full.sqlite"
    saved_store = store(path)
    original_connect = sqlite3.connect

    class FullOnInsert:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters: Any = ()) -> Any:
            if sql.startswith("INSERT INTO dispatch_observations"):
                raise sqlite3.OperationalError("database or disk is full")
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._connection, name)

    def connect(database: str | Path, **kwargs: Any) -> FullOnInsert:
        return FullOnInsert(original_connect(database, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(StorageUnavailable) as error:
        saved_store.register(make_observation())
    assert "SQL" not in str(error.value) and "observation.one" not in str(error.value)
    assert saved_store.list_observations().through_sequence == 0


def test_clock_failure_and_rollback_do_not_write(tmp_path: Path) -> None:
    moments = iter((_NOW, _NOW.replace(hour=8)))
    saved_store = store(tmp_path / "clock.sqlite", lambda: next(moments))
    saved_store.register(make_observation())
    with pytest.raises(StorageUnavailable):
        saved_store.register(make_observation(observation_id="observation.backwards"))
    assert saved_store.list_observations().through_sequence == 1


def test_cursor_ahead_of_head_is_invalid_without_mutation(tmp_path: Path) -> None:
    saved_store = store(tmp_path / "future.sqlite")
    add(saved_store, 1)
    with pytest.raises(DispatchObservationInvalidInput):
        saved_store.list_observations(
            cursor=FixtureDispatchObservationCursor(
                runtime_id="runtime.observation",
                intent_id=None,
                after_sequence=0,
                through_sequence=2,
            )
        )
    assert saved_store.list_observations().through_sequence == 1


def _process(script: Path, path: Path, mode: str, *args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, str(script), str(path), mode, *args],
        cwd=Path(__file__).parents[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_ready(paths: list[Path], processes: list[subprocess.Popen[str]]) -> None:
    deadline = time.monotonic() + 20
    while not all(path.exists() for path in paths):
        if time.monotonic() >= deadline:
            for process in processes:
                process.kill()
            raise TimeoutError("process race workers did not reach the gate")
        time.sleep(0.01)


def test_init_and_register_process_exit_boundaries_are_recoverable(tmp_path: Path) -> None:
    script = Path(__file__).parents[1] / "dispatch_observation_process.py"
    for mode, code, expected in (
        ("init-before", 51, ()),
        ("init-after", 52, ()),
    ):
        path = tmp_path / f"{mode}.sqlite"
        process = subprocess.run(
            [sys.executable, str(script), str(path), mode],
            cwd=Path(__file__).parents[2],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert process.returncode == code, process.stderr
        reopened = store(path)
        assert reopened.list_observations().summaries == expected
    for mode, code, should_exist in (
        ("register-before", 53, False),
        ("register-after", 54, True),
    ):
        path = tmp_path / f"{mode}.sqlite"
        SQLiteFixtureDispatchObservationStore(path, "runtime.observation")
        process = subprocess.run(
            [sys.executable, str(script), str(path), mode],
            cwd=Path(__file__).parents[2],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert process.returncode == code, process.stderr
        reopened = store(path)
        actual = reopened.get_observation("observation.process")
        assert (actual is not None) is should_exist


def test_process_races_serialize_init_same_id_and_scope_conflicts(tmp_path: Path) -> None:
    script = Path(__file__).parents[1] / "dispatch_observation_process.py"
    path = tmp_path / "races.sqlite"
    gate = tmp_path / "release"
    ready = [tmp_path / "ready.one", tmp_path / "ready.two"]
    processes = [
        _process(script, path, "race-init", str(gate), str(ready[0])),
        _process(script, path, "race-init", str(gate), str(ready[1])),
    ]
    _wait_ready(ready, processes)
    gate.touch()
    outputs = [process.communicate(timeout=30) for process in processes]
    assert [process.returncode for process in processes] == [0, 0]
    assert [stdout.strip() for stdout, _ in outputs] == ["ok", "ok"]

    for mode, suffixes, expected in (
        ("race-register", (), ["1", "1"]),
        ("race-scope", ("one", "two"), None),
    ):
        race_path = path if mode == "race-register" else tmp_path / "scope-race.sqlite"
        gate = tmp_path / f"{mode}.release"
        ready = [tmp_path / f"{mode}.ready.one", tmp_path / f"{mode}.ready.two"]
        processes = [
            _process(
                script,
                race_path,
                mode,
                str(gate),
                str(ready[index]),
                *(suffixes[index : index + 1]),
            )
            for index in range(2)
        ]
        _wait_ready(ready, processes)
        gate.touch()
        outputs = [process.communicate(timeout=30) for process in processes]
        if mode == "race-register":
            assert [process.returncode for process in processes] == [0, 0]
            assert [stdout.strip() for stdout, _ in outputs] == expected
            assert store(race_path).list_observations().through_sequence == 1
        else:
            assert sorted(process.returncode for process in processes) == [0, 9]
            assert sorted(stdout.strip() for stdout, _ in outputs) == ["1", "conflict"]
            assert store(race_path).list_observations().through_sequence == 1


def test_import_does_not_load_executable_runtime_or_provider_modules() -> None:
    script = """
import sys
import agent_harness.state.dispatch_observations
import agent_harness.state.sqlite_dispatch_observations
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
