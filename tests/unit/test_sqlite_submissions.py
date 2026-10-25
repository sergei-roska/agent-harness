import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_harness.contracts import FixtureSubmissionRequest, RunScope
from agent_harness.state import (
    FixtureSubmissionCursor,
    SQLiteFixtureSubmissionStore,
    StorageCorruptionError,
    SubmissionCatalogFull,
    SubmissionConflict,
    SubmissionInvalidInput,
    UnsupportedStorageFormat,
)


def request(
    submission_id: str = "submission.one",
    *,
    project_id: str = "project.one",
    task_id: str = "task.one",
    run_id: str = "run.one",
    actor_ref: str = "actor.one",
    requested_at: datetime | str = "2026-10-25T10:00:00Z",
) -> FixtureSubmissionRequest:
    spec_json = "{}"
    requested = (
        datetime.fromisoformat(requested_at.replace("Z", "+00:00"))
        if isinstance(requested_at, str)
        else requested_at
    )
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id=submission_id,
        runtime_id="runtime.one",
        actor_ref=actor_ref,
        requested_at=requested,
        scope=RunScope(project_id=project_id, task_id=task_id, run_id=run_id),
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def test_register_reopen_exact_retry_and_bounded_pages(tmp_path: Path) -> None:
    path = tmp_path / "submissions.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    first = store.register(request())
    assert first.receipt.sequence == 1
    assert store.get_submission("submission.one") == first
    reopened = SQLiteFixtureSubmissionStore(path, "runtime.one")
    assert reopened.register(request()) == first
    page = reopened.list_submissions(limit=1)
    assert page.runtime_id == "runtime.one"
    assert page.through_sequence == 1
    assert page.summaries[0].receipt == first.receipt
    assert not hasattr(page.summaries[0], "spec_json")
    assert page.next_cursor is None
    assert (
        reopened.list_submissions(
            cursor=FixtureSubmissionCursor(
                runtime_id="runtime.one", after_sequence=1, through_sequence=1
            )
        ).summaries
        == ()
    )


def test_changed_identity_and_project_task_scope_conflict(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.one")
    original = request()
    store.register(original)
    changed = request(actor_ref="actor.two")
    with pytest.raises(SubmissionConflict):
        store.register(changed)
    with pytest.raises(SubmissionConflict):
        store.register(request("submission.two", run_id="run.two"))
    different_project = store.register(request("submission.three", project_id="project.two"))
    assert different_project.receipt.sequence == 2


def test_strict_arguments_and_runtime_pinning(tmp_path: Path) -> None:
    path = tmp_path / "submissions.sqlite"
    with pytest.raises(SubmissionInvalidInput):
        SQLiteFixtureSubmissionStore(path, "Bad Runtime")
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    with pytest.raises(SubmissionInvalidInput):
        store.list_submissions(limit=True)
    with pytest.raises(SubmissionInvalidInput):
        store.get_submission("Bad ID")
    with pytest.raises(SubmissionConflict):
        store.register(request("submission.other").model_copy(update={"runtime_id": "runtime.two"}))
    with pytest.raises(SubmissionInvalidInput):
        store.list_submissions(
            cursor=FixtureSubmissionCursor(
                runtime_id="runtime.two", after_sequence=0, through_sequence=0
            )
        )


def test_foreign_runtime_is_refused_without_mutation(tmp_path: Path) -> None:
    path = tmp_path / "submissions.sqlite"
    SQLiteFixtureSubmissionStore(path, "runtime.one")
    before = path.read_bytes()
    with pytest.raises(SubmissionConflict):
        SQLiteFixtureSubmissionStore(path, "runtime.two")
    assert path.read_bytes() == before


def test_non_sqlite_file_is_unsupported_and_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "foreign.sqlite"
    path.write_bytes(b"foreign content")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureSubmissionStore(path, "runtime.one")
    assert path.read_bytes() == b"foreign content"


def test_corrupt_selected_payload_and_head_are_not_absence(tmp_path: Path) -> None:
    path = tmp_path / "submissions.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    store.register(request())
    connection = sqlite3.connect(path)
    connection.execute("UPDATE submissions SET request_json = '{}' WHERE sequence = 1")
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        store.get_submission("submission.one")

    clean_path = tmp_path / "head.sqlite"
    clean = SQLiteFixtureSubmissionStore(clean_path, "runtime.one")
    clean.register(request())
    connection = sqlite3.connect(clean_path)
    connection.execute("DELETE FROM submission_head")
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        clean.list_submissions()


def test_capacity_and_exact_retry_precedence(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "full.sqlite", "runtime.one")
    original = request()
    store.register(original)
    connection = sqlite3.connect(store._path)
    for sequence in range(2, 1025):
        item = request(
            f"submission.{sequence}",
            project_id=f"project.{sequence}",
            task_id=f"task.{sequence}",
        )
        from agent_harness.state.sqlite_submissions import _canonical

        encoded = _canonical(item)
        digest = hashlib.sha256(encoded.encode("ascii")).hexdigest()
        index_digest = SQLiteFixtureSubmissionStore._index_digest(
            sequence,
            "runtime.one",
            item.submission_id,
            item.scope.project_id,
            item.scope.task_id,
            digest,
        )
        receipt = {
            "schema_version": 1,
            "runtime_id": "runtime.one",
            "submission_id": item.submission_id,
            "scope": item.scope.model_dump(mode="json"),
            "sequence": sequence,
            "request_sha256": digest,
            "recorded_at": datetime(2026, 10, 25, tzinfo=UTC).isoformat().replace("+00:00", "Z"),
        }
        connection.execute(
            "INSERT INTO submissions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                sequence,
                item.submission_id,
                item.scope.project_id,
                item.scope.task_id,
                digest,
                encoded,
                json.dumps(receipt, sort_keys=True, separators=(",", ":")),
                index_digest,
            ),
        )
    connection.execute("UPDATE submission_head SET sequence=1024")
    connection.commit()
    connection.close()
    assert store.register(original).receipt.sequence == 1
    with pytest.raises(SubmissionConflict):
        store.register(request("submission.changed", project_id="project.one", task_id="task.one"))
    with pytest.raises(SubmissionCatalogFull):
        store.register(request("submission.new", project_id="project.new", task_id="task.new"))


def test_cursor_watermark_excludes_later_append(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.one")
    store.register(request())
    first = store.list_submissions(limit=1)
    assert first.through_sequence == 1
    store.register(request("submission.two", project_id="project.two", task_id="task.two"))
    assert first.next_cursor is None
    assert (
        store.list_submissions(
            cursor=FixtureSubmissionCursor(
                runtime_id="runtime.one", after_sequence=0, through_sequence=1
            )
        ).through_sequence
        == 1
    )


def test_cursor_object_is_typed_before_database_io(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.one")
    with pytest.raises(SubmissionInvalidInput):
        store.list_submissions(cursor={"runtime_id": "runtime.one"})  # type: ignore[arg-type]


def test_oversized_metadata_and_type_shifted_head_are_corruption(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    db = sqlite3.connect(path)
    db.execute("UPDATE submission_metadata SET value = ? WHERE key='runtime_id'", ("x" * 100_000,))
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.list_submissions()

    head_path = tmp_path / "head-type.sqlite"
    head_store = SQLiteFixtureSubmissionStore(head_path, "runtime.one")
    db = sqlite3.connect(head_path)
    db.execute("UPDATE submission_head SET sequence='not-an-integer'")
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        head_store.list_submissions()


@pytest.mark.parametrize("operation", ["get", "register", "list"])
def test_duplicated_identity_drift_is_detected_before_selection(
    tmp_path: Path, operation: str
) -> None:
    path = tmp_path / f"drift-{operation}.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    store.register(request())
    db = sqlite3.connect(path)
    db.execute("UPDATE submissions SET submission_id='submission.hidden'")
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        if operation == "get":
            store.get_submission("submission.one")
        elif operation == "register":
            store.register(request())
        else:
            store.list_submissions()


@pytest.mark.parametrize("phase", ["before", "after"])
def test_real_commit_process_exit_preserves_protocol_outcome(tmp_path: Path, phase: str) -> None:
    path = tmp_path / f"{phase}.sqlite"
    SQLiteFixtureSubmissionStore(path, "runtime.one")
    root = Path(__file__).parents[1]
    completed = subprocess.run(
        [sys.executable, str(root / "submission_catalog_process.py"), str(path), phase],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert completed.returncode == (31 if phase == "before" else 32)
    reopened = SQLiteFixtureSubmissionStore(path, "runtime.one")
    if phase == "before":
        assert reopened.get_submission("submission.crash") is None
        crash_request = request(
            "submission.crash",
            project_id="project.crash",
            task_id="task.crash",
            run_id="run.crash",
            requested_at="2026-10-25T00:00:00Z",
        )
        saved = reopened.register(crash_request)
        assert reopened.register(crash_request) == saved
    else:
        recovered = reopened.get_submission("submission.crash")
        assert recovered is not None
        assert (
            reopened.register(
                request(
                    "submission.crash",
                    project_id="project.crash",
                    task_id="task.crash",
                    run_id="run.crash",
                    requested_at="2026-10-25T00:00:00Z",
                )
            )
            == recovered
        )
