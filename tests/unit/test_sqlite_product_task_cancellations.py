from __future__ import annotations

import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import agent_harness.state.sqlite_product_task_cancellations as cancellation_storage
from agent_harness.contracts import ProductTaskCancellationRequest
from agent_harness.state import (
    ProductTaskCancellationInvalidInput,
    ProductTaskCancellationPageCursor,
    ProductTaskCancellationProjectPageCursor,
    SQLiteProductTaskCancellationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

PROJECT = "project.cancel"
TASK = "task.cancel"


def request_json(
    project_id: str = PROJECT,
    task_id: str = TASK,
    client_request_id: str = "cancel.request",
) -> bytes:
    request = ProductTaskCancellationRequest(
        project_id=project_id,
        task_id=task_id,
        client_request_id=client_request_id,
    )
    return request.canonical_request_json.encode("ascii")


def store_at(path: Path, *, timeout: float = 0.05) -> SQLiteProductTaskCancellationStore:
    return SQLiteProductTaskCancellationStore.initialize(path, timeout=timeout)


def test_store_is_explicit_and_exact_request_replay_returns_retained_receipt(
    tmp_path: Path,
) -> None:
    path = tmp_path / "product-task-cancellations.sqlite"
    with pytest.raises(StorageUnavailable):
        SQLiteProductTaskCancellationStore(path)
    assert not path.exists()

    store = store_at(path)
    first = store.register(request_json())
    replay = store.register(request_json())

    assert first == replay
    assert first.receipt.sequence == 1
    assert first.receipt.request_status == "REQUESTED"
    assert first.receipt.request_sha256 == first.request.request_sha256
    assert store.get_by_identity(PROJECT, TASK, "cancel.request") == first
    assert store.get_by_identity(PROJECT, TASK, "missing.request") is None


def test_request_identity_is_scoped_to_project_and_task(tmp_path: Path) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    first = store.register(request_json())
    second_task = store.register(request_json(task_id="task.other"))
    other_project = store.register(request_json(project_id="project.other"))

    assert (
        first.receipt.sequence,
        second_task.receipt.sequence,
        other_project.receipt.sequence,
    ) == (
        1,
        2,
        3,
    )
    assert store.get_by_identity(PROJECT, TASK, "cancel.request") == first
    assert store.get_by_identity(PROJECT, "task.other", "cancel.request") == second_task
    assert store.get_by_identity("project.other", TASK, "cancel.request") == other_project
    assert store.get_by_identity(PROJECT, "task.foreign", "cancel.request") is None
    assert tuple(
        item.request.task_id for item in store.list_for_task(PROJECT, "task.other").requests
    ) == ("task.other",)


def test_task_page_is_bounded_ordered_and_pinned_to_its_high_water_mark(
    tmp_path: Path,
) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    for index in range(3):
        store.register(request_json(client_request_id=f"cancel.{index}"))

    first = store.list_for_task(PROJECT, TASK, limit=2)
    assert tuple(item.receipt.sequence for item in first.requests) == (1, 2)
    assert first.next_cursor is not None
    assert first.next_cursor.through_sequence == 3

    store.register(request_json(client_request_id="cancel.later"))
    second = store.list_for_task(PROJECT, TASK, limit=2, cursor=first.next_cursor)
    assert tuple(item.receipt.sequence for item in second.requests) == (3,)
    assert second.through_sequence == 3
    assert second.next_cursor is None


def test_project_page_filters_global_order_and_pins_its_high_water_mark(
    tmp_path: Path,
) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    store.register(request_json(project_id="project.other", client_request_id="other.1"))
    store.register(request_json(client_request_id="cancel.1"))
    store.register(request_json(client_request_id="cancel.2"))

    first = store.list_for_project(PROJECT, limit=1)
    assert tuple(item.receipt.sequence for item in first.requests) == (2,)
    assert first.next_cursor is not None
    assert first.next_cursor.after_sequence == 2
    assert first.next_cursor.through_sequence == 3

    store.register(request_json(client_request_id="cancel.later"))
    second = store.list_for_project(PROJECT, limit=1, cursor=first.next_cursor)
    assert tuple(item.receipt.sequence for item in second.requests) == (3,)
    assert second.through_sequence == 3
    assert second.next_cursor is None


def test_project_scan_can_return_an_empty_page_with_a_bounded_next_cursor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    store.register(request_json(project_id="project.other", client_request_id="other.1"))
    store.register(request_json(project_id="project.other", client_request_id="other.2"))
    store.register(request_json(client_request_id="cancel.target"))
    monkeypatch.setattr(cancellation_storage, "_MAX_PROJECT_SCAN_ROWS", 2)

    first = store.list_for_project(PROJECT)
    assert first.requests == ()
    assert first.next_cursor is not None
    assert first.next_cursor.after_sequence == 2

    second = store.list_for_project(PROJECT, cursor=first.next_cursor)
    assert tuple(item.receipt.sequence for item in second.requests) == (3,)
    assert second.next_cursor is None


def test_project_scan_validates_foreign_project_rows_before_filtering(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = store_at(path)
    store.register(request_json(project_id="project.other", client_request_id="other.1"))
    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TRIGGER requests_no_update")
        connection.execute(
            "UPDATE requests SET request_json=? WHERE sequence=1",
            (
                request_json(project_id="project.other", client_request_id="tampered").decode(
                    "ascii"
                ),
            ),
        )
        connection.execute(
            "CREATE TRIGGER requests_no_update BEFORE UPDATE ON requests "
            "BEGIN SELECT RAISE(ABORT, 'Product Task cancellation intent is immutable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(StorageCorruptionError):
        store.list_for_project(PROJECT)


def test_pages_reject_a_cursor_from_another_task(tmp_path: Path) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    store.register(request_json())
    cursor = ProductTaskCancellationPageCursor(
        project_id=PROJECT,
        task_id=TASK,
        after_sequence=0,
        through_sequence=1,
    )

    with pytest.raises(ProductTaskCancellationInvalidInput):
        store.list_for_task(PROJECT, "task.other", cursor=cursor)


def test_project_page_rejects_a_cursor_from_another_project(tmp_path: Path) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    store.register(request_json())
    cursor = ProductTaskCancellationProjectPageCursor(
        project_id="project.other", after_sequence=0, through_sequence=1
    )

    with pytest.raises(ProductTaskCancellationInvalidInput):
        store.list_for_project(PROJECT, cursor=cursor)


@pytest.mark.parametrize(
    "payload",
    (
        b"",
        b"{",
        b'{"client_request_id":"cancel.request"}',
        b'{"client_request_id":"cancel.request","project_id":"project.cancel",'
        b'"task_id":"task.cancel","extra":"refused"}',
        b'{ "client_request_id":"cancel.request","project_id":"project.cancel",'
        b'"task_id":"task.cancel","schema_version":1}',
    ),
)
def test_registration_rejects_invalid_or_noncanonical_request_json(
    tmp_path: Path, payload: bytes
) -> None:
    store = store_at(tmp_path / "cancellations.sqlite")
    with pytest.raises(ProductTaskCancellationInvalidInput):
        store.register(payload)

    assert store.list_for_task(PROJECT, TASK).requests == ()


def test_concurrent_exact_registration_converges_on_one_retained_request(
    tmp_path: Path,
) -> None:
    store = store_at(tmp_path / "cancellations.sqlite", timeout=1)
    payload = request_json()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(store.register, (payload, payload)))

    assert results[0] == results[1]
    assert results[0].receipt.sequence == 1
    assert len(store.list_for_task(PROJECT, TASK).requests) == 1


def test_retry_after_process_exit_after_commit_returns_the_retained_request(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = store_at(path)
    payload = request_json()
    script = """
import os
import sys

from pathlib import Path

from agent_harness.state import SQLiteProductTaskCancellationStore

SQLiteProductTaskCancellationStore(Path(sys.argv[1])).register(sys.stdin.buffer.read())
os._exit(86)
"""
    child = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        input=payload,
        capture_output=True,
        check=False,
    )

    assert child.returncode == 86
    retained = store.register(payload)
    assert retained.receipt.sequence == 1
    assert len(store.list_for_task(PROJECT, TASK).requests) == 1


def test_record_tampering_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = store_at(path)
    store.register(request_json(client_request_id="cancel.first"))
    store.register(request_json(client_request_id="cancel.second"))

    connection = sqlite3.connect(path)
    try:
        connection.execute("DROP TRIGGER requests_no_update")
        connection.execute(
            "UPDATE requests SET request_json=? WHERE client_request_id=?",
            (request_json(client_request_id="cancel.changed").decode("ascii"), "cancel.first"),
        )
        connection.execute(
            "CREATE TRIGGER requests_no_update BEFORE UPDATE ON requests "
            "BEGIN SELECT RAISE(ABORT, 'Product Task cancellation intent is immutable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_identity(PROJECT, TASK, "cancel.first")


def test_busy_database_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "cancellations.sqlite"
    store = store_at(path, timeout=0.01)
    store.register(request_json())
    blocker = sqlite3.connect(path, timeout=0.01, isolation_level=None)
    try:
        blocker.execute("BEGIN EXCLUSIVE")
        with pytest.raises(StorageUnavailable, match="busy"):
            store.get_by_identity(PROJECT, TASK, "cancel.request")
    finally:
        if blocker.in_transaction:
            blocker.rollback()
        blocker.close()


def test_initializer_refuses_an_unrelated_sqlite_database_without_mutation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "foreign.sqlite"
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE foreign_data (value TEXT)")
        connection.execute("INSERT INTO foreign_data VALUES ('retained')")
        connection.commit()
    finally:
        connection.close()
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductTaskCancellationStore.initialize(path)

    assert path.read_bytes() == before
