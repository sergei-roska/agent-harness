import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_harness.contracts import RunScope
from agent_harness.state.cancellations import (
    CancellationConflict,
    CancellationInvalidInput,
    CancellationStoreFull,
    FixtureCancellationCursor,
    FixtureCancellationPage,
    FixtureCancellationReceipt,
    FixtureCancellationRequest,
    FixtureCancellationSummary,
    StoredFixtureCancellation,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore

RUNTIME = "runtime.one"


def request(
    submission_id: str = "submission.one",
    *,
    request_id: str | None = None,
    project_id: str = "project.one",
    task_id: str = "task.one",
    run_id: str = "run.one",
    actor_ref: str = "actor.one",
    requested_at: datetime | None = None,
) -> FixtureCancellationRequest:
    return FixtureCancellationRequest(
        request_id=request_id or f"cancel.{submission_id.split('.')[-1]}",
        submission_id=submission_id,
        runtime_id=RUNTIME,
        scope=RunScope(project_id=project_id, task_id=task_id, run_id=run_id),
        actor_ref=actor_ref,
        requested_at=requested_at or datetime(2026, 10, 29, 10, tzinfo=UTC),
    )


def open_store(tmp_path: Path, **keywords: float) -> SQLiteFixtureCancellationStore:
    return SQLiteFixtureCancellationStore(tmp_path / "cancellations.sqlite", RUNTIME, **keywords)


def test_create_replay_reopen_and_first_wins(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    first = store.register(request())
    assert first.created is True
    assert first.stored.receipt.sequence == 1
    assert first.stored.receipt.submission_id == "submission.one"
    assert store.get_request("submission.one") == first.stored
    assert store.get_request("submission.two") is None

    reopened = open_store(tmp_path)
    replay = reopened.register(request())
    assert replay.created is False and replay.stored == first.stored

    different_actor_and_time = request(
        actor_ref="actor.two", requested_at=datetime(2026, 10, 29, 11, tzinfo=UTC)
    )
    again = reopened.register(different_actor_and_time)
    assert again.created is False
    assert again.stored == first.stored
    assert again.stored.request.actor_ref == "actor.one"
    assert reopened.list_requests().through_sequence == 1


def test_first_wins_ignores_a_different_request_id_but_refuses_a_different_scope(
    tmp_path: Path,
) -> None:
    store = open_store(tmp_path)
    first = store.register(request())
    other_id = store.register(request(request_id="cancel.other"))
    assert other_id.created is False and other_id.stored == first.stored
    with pytest.raises(CancellationConflict):
        store.register(request(run_id="run.two"))
    with pytest.raises(CancellationConflict):
        store.register(request("submission.two", request_id="cancel.one"))
    assert store.list_requests().through_sequence == 1


def test_strict_arguments_runtime_pinning_and_escape_hatch_revalidation(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    with pytest.raises(CancellationInvalidInput):
        SQLiteFixtureCancellationStore(path, "Bad Runtime")
    with pytest.raises(CancellationInvalidInput):
        SQLiteFixtureCancellationStore(path, RUNTIME, timeout=10**1000)
    with pytest.raises(CancellationInvalidInput):
        SQLiteFixtureCancellationStore(str(path), RUNTIME)  # type: ignore[arg-type]
    with pytest.raises(CancellationInvalidInput):
        SQLiteFixtureCancellationStore(tmp_path / "missing" / "c.sqlite", RUNTIME)
    assert not path.exists()
    store = open_store(tmp_path)
    with pytest.raises(CancellationInvalidInput):
        store.list_requests(limit=True)
    with pytest.raises(CancellationInvalidInput):
        store.list_requests(limit=65)
    with pytest.raises(CancellationInvalidInput):
        store.get_request("Bad ID")
    with pytest.raises(CancellationInvalidInput):
        store.register(object())  # type: ignore[arg-type]
    with pytest.raises(CancellationConflict):
        store.register(request("submission.other").model_copy(update={"runtime_id": "runtime.two"}))
    broken = request("submission.broken").model_copy(update={"actor_ref": "Bad Actor"})
    with pytest.raises(CancellationInvalidInput):
        store.register(broken)
    with pytest.raises(CancellationInvalidInput):
        store.list_requests(
            cursor=FixtureCancellationCursor(
                runtime_id="runtime.two", after_sequence=0, through_sequence=0
            )
        )
    assert store.list_requests().summaries == ()


def test_foreign_runtime_is_refused_without_mutation(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    store.register(request())
    path = tmp_path / "cancellations.sqlite"
    before = path.read_bytes()
    with pytest.raises(CancellationConflict):
        SQLiteFixtureCancellationStore(path, "runtime.two")
    assert path.read_bytes() == before


def test_pagination_is_bounded_and_fixed_at_its_watermark(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    for number in range(70):
        store.register(
            request(f"submission.n{number}", project_id=f"project.n{number}", task_id="task.one")
        )
    first = store.list_requests(limit=64)
    assert len(first.summaries) == 64
    assert first.through_sequence == 70
    assert first.next_cursor is not None
    store.register(request("submission.late", project_id="project.late"))
    second = store.list_requests(limit=64, cursor=first.next_cursor)
    assert [item.receipt.sequence for item in second.summaries] == [65, 66, 67, 68, 69, 70]
    assert second.next_cursor is None
    assert store.list_requests().through_sequence == 71

    singles = store.list_requests(limit=1)
    assert len(singles.summaries) == 1 and singles.next_cursor is not None
    assert singles.next_cursor.after_sequence == 1
    with pytest.raises(CancellationInvalidInput):
        store.list_requests(limit=0)
    with pytest.raises(CancellationInvalidInput):
        store.list_requests(
            cursor=FixtureCancellationCursor(
                runtime_id=RUNTIME, after_sequence=0, through_sequence=999
            )
        )
    assert not hasattr(singles.summaries[0], "request")


def test_page_and_cursor_contracts_reject_inconsistent_shapes() -> None:
    stored = StoredFixtureCancellation(
        request=request(),
        receipt=FixtureCancellationReceipt(
            runtime_id=RUNTIME,
            request_id="cancel.one",
            submission_id="submission.one",
            scope=request().scope,
            sequence=1,
            request_sha256=request().request_sha256,
            recorded_at=datetime(2026, 10, 29, 10, tzinfo=UTC),
        ),
    )
    summary = FixtureCancellationSummary(
        receipt=stored.receipt,
        actor_ref="actor.one",
        requested_at=stored.request.requested_at,
    )
    with pytest.raises(ValueError):
        FixtureCancellationCursor(runtime_id=RUNTIME, after_sequence=2, through_sequence=1)
    with pytest.raises(ValueError):
        FixtureCancellationPage(
            runtime_id=RUNTIME, summaries=(summary,), through_sequence=0, next_cursor=None
        )
    with pytest.raises(ValueError):
        FixtureCancellationPage(
            runtime_id="runtime.two", summaries=(summary,), through_sequence=1, next_cursor=None
        )
    with pytest.raises(ValueError):
        StoredFixtureCancellation(
            request=request(actor_ref="actor.two"),
            receipt=stored.receipt,
        )


def test_capacity_is_1024_and_exact_replay_wins_over_capacity(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    for number in range(1, 1025):
        outcome = store.register(request(f"submission.f{number}", project_id=f"project.f{number}"))
        assert outcome.stored.receipt.sequence == number
    assert store.list_requests().through_sequence == 1024
    with pytest.raises(CancellationStoreFull):
        store.register(request("submission.overflow", project_id="project.overflow"))
    replay = store.register(request("submission.f5", project_id="project.f5"))
    assert replay.created is False and replay.stored.receipt.sequence == 5
    assert store.get_request("submission.overflow") is None


def test_concurrent_registration_of_one_submission_has_one_creator(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    SQLiteFixtureCancellationStore(path, RUNTIME)
    gate = threading.Barrier(8)
    results: list[bool] = []
    stored: list[StoredFixtureCancellation] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        store = SQLiteFixtureCancellationStore(path, RUNTIME, timeout=10)
        gate.wait(20)
        try:
            outcome = store.register(request(actor_ref=f"actor.t{index}"))
        except BaseException as error:  # noqa: BLE001 - surfaced below
            with lock:
                errors.append(error)
            return
        with lock:
            results.append(outcome.created)
            stored.append(outcome.stored)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert errors == []
    assert sorted(results) == [False] * 7 + [True]
    assert len({item.receipt.sequence for item in stored}) == 1
    assert len({item.request.actor_ref for item in stored}) == 1
    assert SQLiteFixtureCancellationStore(path, RUNTIME).list_requests().through_sequence == 1


def test_concurrent_registration_of_distinct_submissions_assigns_distinct_sequences(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cancellations.sqlite"
    SQLiteFixtureCancellationStore(path, RUNTIME)
    gate = threading.Barrier(6)
    sequences: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        store = SQLiteFixtureCancellationStore(path, RUNTIME, timeout=10)
        gate.wait(20)
        try:
            outcome = store.register(
                request(f"submission.d{index}", project_id=f"project.d{index}")
            )
        except BaseException as error:  # noqa: BLE001 - surfaced below
            with lock:
                errors.append(error)
            return
        with lock:
            sequences.append(outcome.stored.receipt.sequence)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert errors == []
    assert sorted(sequences) == [1, 2, 3, 4, 5, 6]


def test_busy_database_is_unavailable_and_retryable(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = SQLiteFixtureCancellationStore(path, RUNTIME)
    store.register(request())
    blocker = sqlite3.connect(path, timeout=0, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(StorageUnavailable):
            store.get_request("submission.one")
        with pytest.raises(StorageUnavailable):
            store.register(request("submission.two", project_id="project.two"))
        with pytest.raises(StorageUnavailable):
            store.list_requests()
    finally:
        blocker.rollback()
        blocker.close()
    assert store.get_request("submission.one") is not None
    assert store.get_request("submission.two") is None


def test_non_sqlite_file_and_foreign_formats_are_unsupported_and_unchanged(
    tmp_path: Path,
) -> None:
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"not a sqlite database at all")
    before = junk.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(junk, RUNTIME)
    assert junk.read_bytes() == before

    for application_id, version in ((1096111180, 1), (1096111183, 2), (1, 1)):
        path = tmp_path / f"foreign-{application_id}-{version}.sqlite"
        database = sqlite3.connect(path)
        database.execute("CREATE TABLE other (value TEXT)")
        database.execute(f"PRAGMA application_id={application_id}")
        database.execute(f"PRAGMA user_version={version}")
        database.commit()
        database.close()
        before = path.read_bytes()
        with pytest.raises(UnsupportedStorageFormat):
            SQLiteFixtureCancellationStore(path, RUNTIME)
        assert path.read_bytes() == before


def mutate(path: Path, statement: str, *parameters: object) -> None:
    database = sqlite3.connect(path, isolation_level=None)
    try:
        database.execute(statement, parameters)
    finally:
        database.close()


_PAYLOAD_CORRUPTION = [
    "UPDATE cancellations SET request_json = '{}'",
    "UPDATE cancellations SET request_json = request_json || ' '",
    "UPDATE cancellations SET receipt_json = receipt_json || ' '",
    "UPDATE cancellations SET request_json = zeroblob(10)",
]
_INDEX_CORRUPTION = [
    "UPDATE cancellation_head SET sequence = 5",
    "UPDATE cancellation_head SET sequence = 'x'",
    "DELETE FROM cancellations",
    "UPDATE cancellations SET index_sha256 = '" + "0" * 64 + "'",
    "UPDATE cancellations SET project_id = 'project.drift'",
    "UPDATE cancellations SET request_id = 'cancel.drift'",
    "UPDATE cancellations SET sequence = 7",
    "UPDATE cancellation_metadata SET value = 'other' WHERE key = 'format_id'",
    "DELETE FROM cancellation_metadata WHERE key = 'format_version'",
]


@pytest.mark.parametrize("statement", _PAYLOAD_CORRUPTION + _INDEX_CORRUPTION)
def test_corrupt_rows_head_and_metadata_are_corruption_not_absence(
    tmp_path: Path, statement: str
) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = SQLiteFixtureCancellationStore(path, RUNTIME)
    store.register(request())
    mutate(path, statement)
    with pytest.raises(StorageCorruptionError):
        store.list_requests()
    if statement in _INDEX_CORRUPTION:
        with pytest.raises(StorageCorruptionError):
            store.get_request("submission.two")
        with pytest.raises(StorageCorruptionError):
            store.register(request("submission.two", project_id="project.two"))
    else:
        with pytest.raises(StorageCorruptionError):
            store.get_request("submission.one")
        with pytest.raises(StorageCorruptionError):
            store.register(request())


def test_oversized_json_and_wrong_schema_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = SQLiteFixtureCancellationStore(path, RUNTIME)
    store.register(request())
    mutate(path, "UPDATE cancellations SET request_json = ?", "x" * 5000)
    with pytest.raises(StorageCorruptionError):
        store.get_request("submission.one")

    other = tmp_path / "schema.sqlite"
    SQLiteFixtureCancellationStore(other, RUNTIME)
    database = sqlite3.connect(other, isolation_level=None)
    database.execute("CREATE TABLE extra (value TEXT)")
    database.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(other, RUNTIME)


def test_header_change_after_open_is_refused_without_mutation(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = SQLiteFixtureCancellationStore(path, RUNTIME)
    store.register(request())
    database = sqlite3.connect(path, isolation_level=None)
    database.execute("PRAGMA application_id = 1096111180")
    database.close()
    before = path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        store.get_request("submission.one")
    with pytest.raises(UnsupportedStorageFormat):
        store.register(request("submission.two", project_id="project.two"))
    assert path.read_bytes() == before
