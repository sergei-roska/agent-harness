import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from agent_harness.contracts import FixtureSubmissionRequest, RunScope
from agent_harness.state import (
    FixtureSubmissionCursor,
    FixtureSubmissionPage,
    FixtureSubmissionReceipt,
    FixtureSubmissionSummary,
    SQLiteFixtureSubmissionStore,
    StorageCorruptionError,
    StorageUnavailable,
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


def test_normalized_spec_encoding_returns_original_receipt(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.one")
    original = request()
    first = store.register(original)
    equivalent = original.model_copy(update={"spec_json": " { } "})
    assert store.register(equivalent) == first


def test_strict_arguments_and_runtime_pinning(tmp_path: Path) -> None:
    path = tmp_path / "submissions.sqlite"
    with pytest.raises(SubmissionInvalidInput):
        SQLiteFixtureSubmissionStore(path, "Bad Runtime")
    with pytest.raises(SubmissionInvalidInput):
        SQLiteFixtureSubmissionStore(path, "runtime.one", timeout=10**1000)
    assert not path.exists()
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


def test_inaccessible_database_parent_is_sanitized_and_chained(tmp_path: Path) -> None:
    blocked = tmp_path / "blocked"
    nested = blocked / "nested"
    nested.mkdir(parents=True)
    original_mode = blocked.stat().st_mode & 0o777
    blocked.chmod(0)
    try:
        with pytest.raises(StorageUnavailable) as captured:
            SQLiteFixtureSubmissionStore(nested / "submissions.sqlite", "runtime.one")
    finally:
        blocked.chmod(original_mode)
    assert isinstance(captured.value.__cause__, PermissionError)
    assert "blocked" not in str(captured.value)


def test_escape_hatch_request_is_revalidated_before_database_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "submissions.sqlite", "runtime.one")
    before = store._path.read_bytes()

    def fail_if_opened(*args: object, **kwargs: object) -> object:
        raise AssertionError("database IO began before request validation")

    monkeypatch.setattr(store, "_connection", fail_if_opened)
    invalid = request().model_copy(update={"actor_ref": "Invalid Actor"})
    with pytest.raises(SubmissionInvalidInput):
        store.register(invalid)
    with pytest.raises(SubmissionInvalidInput):
        store.get_submission("Invalid ID")
    assert store._path.read_bytes() == before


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


@pytest.mark.parametrize("header", [(1234, 1), (1096111180, 2)])
def test_wrong_header_or_version_is_unsupported_without_mutation(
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
        SQLiteFixtureSubmissionStore(path, "runtime.one")
    assert path.read_bytes() == before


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


def test_limit_one_and_sixty_four_preserve_fixed_watermark(tmp_path: Path) -> None:
    store = SQLiteFixtureSubmissionStore(tmp_path / "pages.sqlite", "runtime.one")
    for sequence in range(1, 66):
        store.register(
            request(
                f"submission.{sequence}",
                project_id=f"project.{sequence}",
                task_id=f"task.{sequence}",
            )
        )
    page = store.list_submissions(limit=64)
    assert len(page.summaries) == 64
    assert page.through_sequence == 65
    assert page.next_cursor is not None
    store.register(request("submission.66", project_id="project.66", task_id="task.66"))
    final = store.list_submissions(limit=1, cursor=page.next_cursor)
    assert [item.receipt.sequence for item in final.summaries] == [65]
    assert final.through_sequence == 65
    assert final.next_cursor is None
    fresh = store.list_submissions(limit=1)
    assert fresh.through_sequence == 66
    assert [item.receipt.sequence for item in fresh.summaries] == [1]


def test_catalog_page_contract_rejects_mismatched_runtime_and_cursor() -> None:
    first = FixtureSubmissionSummary(
        receipt=FixtureSubmissionReceipt(
            runtime_id="runtime.one",
            submission_id="submission.one",
            scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            sequence=1,
            request_sha256="0" * 64,
            recorded_at=datetime(2026, 10, 25, tzinfo=UTC),
        ),
        actor_ref="actor.one",
        requested_at=datetime(2026, 10, 25, tzinfo=UTC),
        spec_sha256="1" * 64,
    )
    with pytest.raises(ValueError, match="Runtime"):
        FixtureSubmissionPage(
            runtime_id="runtime.two", summaries=(first,), through_sequence=1, next_cursor=None
        )
    with pytest.raises(ValueError, match="cursor"):
        FixtureSubmissionPage(
            runtime_id="runtime.one",
            summaries=(first,),
            through_sequence=2,
            next_cursor=FixtureSubmissionCursor(
                runtime_id="runtime.one", after_sequence=0, through_sequence=2
            ),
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


@pytest.mark.parametrize(
    ("column", "value"),
    [("request_json", "x" * 2_101_249), ("receipt_json", b"{}")],
)
def test_oversized_or_type_shifted_selected_payload_is_corruption(
    tmp_path: Path, column: str, value: str | bytes
) -> None:
    path = tmp_path / f"{column}.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    store.register(request())
    db = sqlite3.connect(path)
    db.execute(f"UPDATE submissions SET {column}=? WHERE sequence=1", (value,))
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.get_submission("submission.one")


@pytest.mark.parametrize("head,delete_sequence", [(2, None), (1, 1)])
def test_head_gap_and_deletion_are_corruption(
    tmp_path: Path, head: int, delete_sequence: int | None
) -> None:
    path = tmp_path / f"head-{head}-{delete_sequence}.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    store.register(request())
    db = sqlite3.connect(path)
    if delete_sequence is not None:
        db.execute("DELETE FROM submissions WHERE sequence=?", (delete_sequence,))
    db.execute("UPDATE submission_head SET sequence=?", (head,))
    db.commit()
    db.close()
    with pytest.raises(StorageCorruptionError):
        store.list_submissions()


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


def _run_race(
    tmp_path: Path,
    path: Path,
    phase: str,
    args: tuple[str, ...] = (),
) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
    root = Path(__file__).parents[1]
    gate = tmp_path / f"{phase}.gate"
    ready_paths = (tmp_path / f"{phase}.one.ready", tmp_path / f"{phase}.two.ready")
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                str(root / "submission_catalog_process.py"),
                str(path),
                phase,
                str(gate),
                str(ready),
                *args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for ready in ready_paths
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(ready.exists() for ready in ready_paths):
            if time.monotonic() >= deadline:
                raise TimeoutError("race workers did not reach the start gate")
            time.sleep(0.01)
        gate.touch()
        completed = tuple(process.communicate(timeout=20) for process in processes)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    return (
        subprocess.CompletedProcess(processes[0].args, processes[0].returncode, *completed[0]),
        subprocess.CompletedProcess(processes[1].args, processes[1].returncode, *completed[1]),
    )


def test_two_process_initialization_converges(tmp_path: Path) -> None:
    path = tmp_path / "race-init.sqlite"
    results = _run_race(tmp_path, path, "race-init")
    assert [item.returncode for item in results] == [0, 0]
    assert (
        SQLiteFixtureSubmissionStore(path, "runtime.one").list_submissions().through_sequence == 0
    )


def test_two_process_same_id_registration_returns_one_receipt(tmp_path: Path) -> None:
    path = tmp_path / "race-same.sqlite"
    SQLiteFixtureSubmissionStore(path, "runtime.one")
    args = ("submission.race", "project.race", "task.race", "run.race")
    results = _run_race(tmp_path, path, "race-register", args)
    assert [item.returncode for item in results] == [0, 0]
    assert [item.stdout.strip() for item in results] == ["1", "1"]
    assert (
        SQLiteFixtureSubmissionStore(path, "runtime.one").list_submissions().through_sequence == 1
    )


def test_two_process_same_scope_registration_has_one_winner(tmp_path: Path) -> None:
    path = tmp_path / "race-scope.sqlite"
    SQLiteFixtureSubmissionStore(path, "runtime.one")
    root = Path(__file__).parents[1]
    gate = tmp_path / "scope.gate"
    ready = (tmp_path / "scope.one.ready", tmp_path / "scope.two.ready")
    args = (
        ("submission.scope.one", "project.scope", "task.scope", "run.one"),
        ("submission.scope.two", "project.scope", "task.scope", "run.two"),
    )
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                str(root / "submission_catalog_process.py"),
                str(path),
                "race-register",
                str(gate),
                str(marker),
                *request_args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for marker, request_args in zip(ready, args, strict=True)
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(marker.exists() for marker in ready):
            if time.monotonic() >= deadline:
                raise TimeoutError("scope race workers did not reach the start gate")
            time.sleep(0.01)
        gate.touch()
        outputs = [process.communicate(timeout=20) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    assert sorted(process.returncode for process in processes) == [0, 9]
    assert sorted(output[0].strip() for output in outputs) == ["1", "conflict"]
    assert (
        SQLiteFixtureSubmissionStore(path, "runtime.one").list_submissions().through_sequence == 1
    )


def test_sqlite_busy_is_classified_as_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one", timeout=0.01)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            store.register(request())
    finally:
        blocker.rollback()
        blocker.close()


def test_sqlite_full_is_classified_as_unavailable_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "full-storage.sqlite"
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    original_connect = sqlite3.connect
    limit_pages = True

    def connect_with_page_limit(
        database: str | Path,
        timeout: float = 5.0,
        detect_types: int = 0,
        isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None = "DEFERRED",
        check_same_thread: bool = True,
        cached_statements: int = 128,
        uri: bool = False,
    ) -> sqlite3.Connection:
        connection = original_connect(
            database,
            timeout=timeout,
            detect_types=detect_types,
            isolation_level=isolation_level,
            check_same_thread=check_same_thread,
            cached_statements=cached_statements,
            uri=uri,
        )
        if limit_pages:
            page_count = connection.execute("PRAGMA page_count").fetchone()[0]
            connection.execute(f"PRAGMA max_page_count={page_count}")
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect_with_page_limit)
    spec_json = '{"value":"' + "a" * 1_000_000 + '"}'
    large_request = FixtureSubmissionRequest(
        test_only=True,
        submission_id="submission.large",
        runtime_id="runtime.one",
        actor_ref="actor.one",
        requested_at=datetime(2026, 10, 25, tzinfo=UTC),
        scope=RunScope(project_id="project.large", task_id="task.large", run_id="run.large"),
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )
    with pytest.raises(StorageUnavailable) as captured:
        store.register(large_request)
    assert isinstance(captured.value.__cause__, sqlite3.OperationalError)
    assert captured.value.__cause__.sqlite_errorcode == sqlite3.SQLITE_FULL

    limit_pages = False
    db = original_connect(path)
    try:
        assert db.execute("SELECT sequence FROM submission_head").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM submissions").fetchone() == (0,)
    finally:
        db.close()
    saved = store.register(large_request)
    assert saved.receipt.sequence == 1
