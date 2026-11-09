"""Durable Product submission queue checks."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_harness.contracts.product_submission import MAX_PRODUCT_SUBMISSION_BYTES
from agent_harness.state import (
    ProductSubmissionConflict,
    ProductSubmissionInvalidInput,
    ProductSubmissionPage,
    ProductSubmissionPageCursor,
    SQLiteProductSubmissionStore,
    StorageCorruptionError,
    StorageUnavailable,
    StoredProductSubmission,
    UnsupportedStorageFormat,
)


def request_json(
    project_id: str = "project.one",
    request_id: str = "request.one",
    goal: str = "Do the requested work.",
) -> bytes:
    return (
        '{"project_id":"'
        + project_id
        + '","client_request_id":"'
        + request_id
        + '","expected_project_revision":1,"goal":"'
        + goal
        + '","acceptance_criteria":["Verify the requested result."]}'
    ).encode("ascii")


def register(
    store: SQLiteProductSubmissionStore,
    project_id: str = "project.one",
    request_id: str = "request.one",
    *,
    goal: str = "Do the requested work.",
    snapshot_id: str = "snapshot.one",
) -> StoredProductSubmission:
    return store.register(request_json(project_id, request_id, goal), snapshot_id)


def test_missing_store_is_not_created_and_explicit_initializer_provisions_it(
    tmp_path: Path,
) -> None:
    path = tmp_path / "product-submissions.sqlite"

    with pytest.raises(StorageUnavailable):
        SQLiteProductSubmissionStore(path)
    assert not path.exists()

    store = SQLiteProductSubmissionStore.initialize(path)
    assert path.is_file()
    assert store.list_queued("project.one").items == ()


def test_initialize_accepts_empty_existing_file_but_refuses_foreign_formats(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty.sqlite"
    empty.touch()
    SQLiteProductSubmissionStore.initialize(empty)
    assert SQLiteProductSubmissionStore(empty).list_queued("project.one").through_sequence == 0

    foreign = tmp_path / "foreign.sqlite"
    foreign.write_bytes(b"foreign")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductSubmissionStore.initialize(foreign)
    assert foreign.read_bytes() == b"foreign"

    wrong_version = tmp_path / "wrong-version.sqlite"
    database = sqlite3.connect(wrong_version)
    database.execute("PRAGMA application_id=1096111185")
    database.execute("PRAGMA user_version=9")
    database.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductSubmissionStore.initialize(wrong_version)


def test_exact_replay_keeps_original_task_and_snapshot_and_scopes_keys_by_project(
    tmp_path: Path,
) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    first = register(store, snapshot_id="snapshot.old")
    replay = store.register(
        b'{ "acceptance_criteria": ["Verify the requested result."], '
        b'"goal": "Do the requested work.", "expected_project_revision": 1, '
        b'"client_request_id": "request.one", "project_id": "project.one" }',
        "snapshot.new",
    )

    assert replay == first
    assert replay.receipt.snapshot_id == "snapshot.old"
    assert store.get_by_request("project.one", "request.one") == first
    assert store.get_by_task("project.one", first.receipt.task_id) == first
    assert store.get_by_request("project.two", "request.one") is None
    assert store.get_by_task("project.two", first.receipt.task_id) is None

    other_project = register(store, "project.two", "request.one")
    assert other_project.receipt.task_id != first.receipt.task_id
    assert other_project.receipt.sequence != first.receipt.sequence


def test_changed_content_under_same_project_request_key_conflicts(tmp_path: Path) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    saved = register(store)

    with pytest.raises(ProductSubmissionConflict):
        register(store, goal="Changed request body.")

    assert store.get_by_request("project.one", "request.one") == saved


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b'{"project_id":"project.one","client_request_id":"request.one",'
        b'"expected_project_revision":1,"goal":"x",'
        b'"acceptance_criteria":["ok"],"unknown":"field"}',
        b'{"project_id":"Invalid ID","client_request_id":"request.one",'
        b'"expected_project_revision":1,"goal":"x",'
        b'"acceptance_criteria":["ok"]}',
    ],
)
def test_invalid_request_payload_is_refused_without_acceptance(
    tmp_path: Path, payload: bytes
) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")

    with pytest.raises(ProductSubmissionInvalidInput):
        store.register(payload, "snapshot.one")

    assert store.list_queued("project.one").items == ()


def test_raw_request_byte_limit_includes_boundary(tmp_path: Path) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    body = request_json()
    exact = (b" " * (MAX_PRODUCT_SUBMISSION_BYTES - len(body))) + body

    accepted = store.register(exact, "snapshot.one")
    assert accepted.receipt.sequence == 1

    with pytest.raises(ProductSubmissionInvalidInput):
        store.register(b" " + exact, "snapshot.one")


def test_queue_pages_use_project_high_water_and_current_queued_membership(
    tmp_path: Path,
) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    first = register(store, "project.one", "request.one")
    register(store, "project.two", "request.two")
    third = register(store, "project.one", "request.three")
    fourth = register(store, "project.one", "request.four")

    page = store.list_queued("project.one", page_size=2)
    assert [item.receipt.sequence for item in page.items] == [
        first.receipt.sequence,
        third.receipt.sequence,
    ]
    assert page.through_sequence == fourth.receipt.sequence
    assert page.next_cursor is not None

    appended = register(store, "project.one", "request.five")
    store.mark_reconciled(
        "project.one", fourth.receipt.task_id, task_revision=2, initial_run_id="run.initial"
    )
    old_walk = store.list_queued("project.one", after=page.next_cursor)
    assert old_walk.items == ()
    assert old_walk.through_sequence == page.through_sequence
    assert old_walk.next_cursor is None

    new_walk = store.list_queued("project.one", page_size=2)
    assert [item.receipt.sequence for item in new_walk.items] == [
        first.receipt.sequence,
        third.receipt.sequence,
    ]
    assert new_walk.through_sequence == appended.receipt.sequence


def test_queue_cursor_and_page_arguments_are_scoped_and_bounded(tmp_path: Path) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    stored = register(store)
    cursor = ProductSubmissionPageCursor(
        project_id="project.other", after_sequence=0, through_sequence=stored.receipt.sequence
    )

    with pytest.raises(ProductSubmissionInvalidInput):
        store.list_queued("project.one", after=cursor)
    with pytest.raises(ProductSubmissionInvalidInput):
        store.list_queued("project.one", page_size=65)
    with pytest.raises(ValidationError, match="ordered list or tuple"):
        ProductSubmissionPage.model_validate(
            {
                "project_id": "project.one",
                "items": set(),
                "through_sequence": stored.receipt.sequence,
            }
        )


def test_reconciliation_is_monotonic_idempotent_and_bound_to_original_facts(
    tmp_path: Path,
) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    saved = register(store)
    reconciled = store.mark_reconciled(
        "project.one", saved.receipt.task_id, task_revision=3, initial_run_id="run.initial"
    )

    assert reconciled.receipt.delivery_state == "RECONCILED"
    assert reconciled.receipt.task_revision == 3
    assert (
        store.mark_reconciled(
            "project.one", saved.receipt.task_id, task_revision=3, initial_run_id="run.initial"
        )
        == reconciled
    )
    assert store.list_queued("project.one").items == ()

    with pytest.raises(ProductSubmissionConflict):
        store.mark_reconciled(
            "project.one", saved.receipt.task_id, task_revision=4, initial_run_id="run.initial"
        )
    with pytest.raises(ProductSubmissionConflict):
        store.mark_reconciled(
            "project.one", saved.receipt.task_id, task_revision=3, initial_run_id="run.other"
        )


def test_reconciliation_revision_must_fit_sqlite_integer_range(tmp_path: Path) -> None:
    store = SQLiteProductSubmissionStore.initialize(tmp_path / "queue.sqlite")
    saved = register(store)

    with pytest.raises(ProductSubmissionInvalidInput):
        store.mark_reconciled(
            "project.one",
            saved.receipt.task_id,
            task_revision=2**63,
            initial_run_id="run.initial",
        )

    unchanged = store.get_by_task("project.one", saved.receipt.task_id)
    assert unchanged is not None
    assert unchanged.receipt.delivery_state == "QUEUED"


def test_delivery_digest_corruption_is_not_reported_as_absence(tmp_path: Path) -> None:
    path = tmp_path / "queue.sqlite"
    store = SQLiteProductSubmissionStore.initialize(path)
    saved = register(store)
    database = sqlite3.connect(path)
    database.execute("UPDATE deliveries SET state_sha256=?", ("0" * 64,))
    database.commit()
    database.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_task("project.one", saved.receipt.task_id)


@pytest.mark.parametrize(
    ("object_kind", "object_name"),
    [("TRIGGER", "submissions_no_update"), ("INDEX", "queued_project_sequence")],
)
def test_missing_schema_object_is_unsupported_without_repair(
    tmp_path: Path, object_kind: str, object_name: str
) -> None:
    path = tmp_path / "queue.sqlite"
    SQLiteProductSubmissionStore.initialize(path)
    database = sqlite3.connect(path)
    database.execute(f"DROP {object_kind} {object_name}")
    database.commit()
    database.close()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductSubmissionStore(path)


def test_immutable_request_payload_corruption_is_detected(tmp_path: Path) -> None:
    path = tmp_path / "queue.sqlite"
    store = SQLiteProductSubmissionStore.initialize(path)
    saved = register(store)
    database = sqlite3.connect(path)
    database.execute("DROP TRIGGER submissions_no_update")
    database.execute(
        "UPDATE submissions SET request_json=? WHERE sequence=?",
        (request_json(goal="changed in storage").decode("ascii"), saved.receipt.sequence),
    )
    database.execute(
        "CREATE TRIGGER submissions_no_update BEFORE UPDATE ON submissions "
        "BEGIN SELECT RAISE(ABORT, 'Product submission request is immutable'); END"
    )
    database.commit()
    database.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_request("project.one", "request.one")


def test_invalid_stored_snapshot_identifier_is_corruption(tmp_path: Path) -> None:
    path = tmp_path / "queue.sqlite"
    store = SQLiteProductSubmissionStore.initialize(path)
    saved = register(store)
    database = sqlite3.connect(path)
    database.execute("DROP TRIGGER submissions_no_update")
    database.execute(
        "UPDATE submissions SET snapshot_id='INVALID ID' WHERE sequence=?",
        (saved.receipt.sequence,),
    )
    database.execute(
        "CREATE TRIGGER submissions_no_update BEFORE UPDATE ON submissions "
        "BEGIN SELECT RAISE(ABORT, 'Product submission request is immutable'); END"
    )
    database.commit()
    database.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_request("project.one", "request.one")


def test_non_ascii_stored_predecessor_digest_is_corruption(tmp_path: Path) -> None:
    path = tmp_path / "queue.sqlite"
    store = SQLiteProductSubmissionStore.initialize(path)
    register(store, request_id="request.one")
    second = register(store, request_id="request.two")
    database = sqlite3.connect(path)
    database.execute("PRAGMA ignore_check_constraints=ON")
    database.execute("DROP TRIGGER submissions_no_update")
    database.execute(
        "UPDATE submissions SET previous_record_sha256=? WHERE sequence=?",
        ("\u00e9", second.receipt.sequence),
    )
    database.execute(
        "CREATE TRIGGER submissions_no_update BEFORE UPDATE ON submissions "
        "BEGIN SELECT RAISE(ABORT, 'Product submission request is immutable'); END"
    )
    database.commit()
    database.close()

    with pytest.raises(StorageCorruptionError):
        store.get_by_task("project.one", second.receipt.task_id)


@pytest.mark.parametrize("phase", ["crash-before-commit", "crash-after-commit"])
def test_process_exit_at_commit_boundary_preserves_recoverable_outcome(
    tmp_path: Path, phase: str
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    SQLiteProductSubmissionStore.initialize(path)
    helper = Path(__file__).parents[1] / "product_submission_process.py"
    completed = subprocess.run(
        [sys.executable, str(helper), str(path), phase],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    expected_exit = 31 if phase == "crash-before-commit" else 32
    assert completed.returncode == expected_exit, completed.stderr
    recovered = SQLiteProductSubmissionStore(path)
    saved = recovered.get_by_request("project.crash", "request.crash")
    if phase == "crash-before-commit":
        assert saved is None
        retry = recovered.register(
            b'{"project_id":"project.crash","client_request_id":"request.crash",'
            b'"expected_project_revision":1,"goal":"Persist this Product submission.",'
            b'"acceptance_criteria":["Stored request can be recovered."]}',
            "snapshot.initial",
        )
        assert retry.receipt.sequence == 1
    else:
        assert saved is not None
        assert saved.receipt.sequence == 1


@pytest.mark.parametrize("phase", ["reconcile-before-commit", "reconcile-after-commit"])
def test_process_exit_during_reconciliation_keeps_one_way_store_state(
    tmp_path: Path, phase: str
) -> None:
    path = tmp_path / f"{phase}.sqlite"
    original = SQLiteProductSubmissionStore.initialize(path)
    saved = register(original)
    helper = Path(__file__).parents[1] / "product_submission_process.py"
    completed = subprocess.run(
        [
            sys.executable,
            str(helper),
            str(path),
            phase,
            "project.one",
            saved.receipt.task_id,
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    expected_exit = 33 if phase == "reconcile-before-commit" else 34
    assert completed.returncode == expected_exit, completed.stderr
    recovered = SQLiteProductSubmissionStore(path)
    current = recovered.get_by_task("project.one", saved.receipt.task_id)
    assert current is not None
    if phase == "reconcile-before-commit":
        assert current.receipt.delivery_state == "QUEUED"
    else:
        assert current.receipt.delivery_state == "RECONCILED"
    retried = recovered.mark_reconciled(
        "project.one", saved.receipt.task_id, task_revision=3, initial_run_id="run.initial"
    )
    assert retried.receipt.delivery_state == "RECONCILED"
    assert (
        recovered.mark_reconciled(
            "project.one", saved.receipt.task_id, task_revision=3, initial_run_id="run.initial"
        )
        == retried
    )


def test_two_process_same_request_registration_converges(tmp_path: Path) -> None:
    path = tmp_path / "race.sqlite"
    SQLiteProductSubmissionStore.initialize(path)
    helper = Path(__file__).parents[1] / "product_submission_process.py"
    gate = tmp_path / "race.gate"
    ready = (tmp_path / "one.ready", tmp_path / "two.ready")
    processes = [
        subprocess.Popen(
            [sys.executable, str(helper), str(path), "race-register", str(gate), str(marker)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for marker in ready
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(marker.exists() for marker in ready):
            if time.monotonic() >= deadline:
                raise TimeoutError("registration workers did not reach the start gate")
            time.sleep(0.01)
        gate.touch()
        outputs = [process.communicate(timeout=20) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    assert [process.returncode for process in processes] == [0, 0]
    assert outputs[0][1] == outputs[1][1] == ""
    assert outputs[0][0].strip() == outputs[1][0].strip()
    assert SQLiteProductSubmissionStore(path).list_queued("project.crash").through_sequence == 1


def test_sqlite_busy_is_classified_as_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    store = SQLiteProductSubmissionStore.initialize(path, timeout=0.01)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            register(store)
    finally:
        blocker.rollback()
        blocker.close()
