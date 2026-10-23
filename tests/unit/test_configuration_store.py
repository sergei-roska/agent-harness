from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from agent_harness.contracts import (
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
)
from agent_harness.state import (
    ProjectRevisionConflict,
    ProjectRevisionMissing,
    SaveResult,
    SnapshotConflict,
    SQLiteConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)


def make_project(
    project_id: str = "project.alpha", revision: int = 1, name: str = "Alpha \u03c0"
) -> ProjectDefinition:
    return ProjectDefinition(
        project_id=project_id,
        config_revision=revision,
        name=name,
        workspace_ref="workspace:alpha",
        project_type="test",
        instructions="instructions \u00e9",
    )


def make_snapshot(
    project: ProjectDefinition, snapshot_id: str = "snapshot.same", text: str = "global \u03c0"
) -> ConfigurationSnapshot:
    return ConfigurationSnapshot(
        snapshot_id=snapshot_id,
        created_at=datetime(2026, 10, 23, 12, tzinfo=UTC),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.default", revision=1, text=text
        ),
        project=project,
    )


def test_concurrent_first_open_initializes_once_repeatedly(tmp_path: Path) -> None:
    for attempt in range(20):
        path = tmp_path / f"init-race-{attempt}.sqlite3"
        start = __import__("threading").Barrier(2)

        def open_store(_: int) -> SQLiteConfigurationStore:
            start.wait()
            return SQLiteConfigurationStore(path)

        with __import__("concurrent.futures").futures.ThreadPoolExecutor(2) as pool:
            stores = list(pool.map(open_store, (1, 2)))
        assert stores[0].list_projects() == ()
        assert stores[1].list_projects() == ()


def test_initialization_reads_ownership_only_after_acquiring_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    path = tmp_path / "synchronized-init.sqlite3"
    first_locked = threading.Event()
    second_attempting_lock = threading.Event()
    release_first = threading.Event()
    order_lock = threading.Lock()
    statements: dict[str, list[str]] = {}
    original_connect = sqlite3.connect

    class SynchronizedConnection(sqlite3.Connection):
        def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
            name = threading.current_thread().name
            normalized = " ".join(sql.upper().split())
            with order_lock:
                statements.setdefault(name, []).append(normalized)
            if normalized == "BEGIN IMMEDIATE" and name == "initializer-first":
                result = super().execute(sql, parameters)
                first_locked.set()
                assert release_first.wait(5)
                return result
            if normalized == "BEGIN IMMEDIATE" and name == "initializer-second":
                second_attempting_lock.set()
            return super().execute(sql, parameters)

    def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        kwargs["factory"] = SynchronizedConnection
        return cast(sqlite3.Connection, original_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", connect)

    def open_store(name: str) -> SQLiteConfigurationStore:
        threading.current_thread().name = name
        return SQLiteConfigurationStore(path)

    with __import__("concurrent.futures").futures.ThreadPoolExecutor(2) as pool:
        first = pool.submit(open_store, "initializer-first")
        assert first_locked.wait(5)
        second = pool.submit(open_store, "initializer-second")
        assert second_attempting_lock.wait(5)
        release_first.set()
        assert first.result(timeout=5).list_projects() == ()
        assert second.result(timeout=5).list_projects() == ()

    for name in ("initializer-first", "initializer-second"):
        statements_for_constructor = statements[name]
        begin_index = statements_for_constructor.index("BEGIN IMMEDIATE")
        ownership_index = statements_for_constructor.index("PRAGMA APPLICATION_ID")
        assert begin_index < ownership_index


def test_relative_path_is_pinned_across_working_directory_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_directory = tmp_path / "first"
    second_directory = tmp_path / "second"
    first_directory.mkdir()
    second_directory.mkdir()
    monkeypatch.chdir(first_directory)
    store = SQLiteConfigurationStore(Path("state.sqlite3"))
    monkeypatch.chdir(second_directory)
    store.save_project_revision(make_project(), None)
    assert (first_directory / "state.sqlite3").exists()
    assert not (second_directory / "state.sqlite3").exists()


def test_close_reopen_round_trips_projects_snapshots_and_scoped_keys(tmp_path: Path) -> None:
    path = tmp_path / "configuration.sqlite3"
    first = SQLiteConfigurationStore(path)
    alpha = make_project("project.alpha")
    beta = make_project("project.beta", name="Beta")
    assert first.save_project_revision(alpha, None) is SaveResult.CREATED
    assert first.save_project_revision(beta, None) is SaveResult.CREATED
    alpha_snapshot = make_snapshot(alpha)
    beta_snapshot = make_snapshot(beta)
    assert first.save_snapshot(alpha_snapshot) is SaveResult.CREATED
    assert first.save_snapshot(beta_snapshot) is SaveResult.CREATED

    reopened = SQLiteConfigurationStore(path)
    assert reopened.get_project_revision("project.alpha", 1) == alpha
    assert reopened.get_latest_project("project.beta") == beta
    assert reopened.get_snapshot("project.alpha", "snapshot.same") == alpha_snapshot
    assert reopened.get_snapshot("project.beta", "snapshot.same") == beta_snapshot
    assert tuple(p.project_id for p in reopened.list_projects()) == (
        "project.alpha",
        "project.beta",
    )
    assert reopened.get_project_revision("project.missing", 1) is None
    assert reopened.get_snapshot("project.alpha", "snapshot.missing") is None


def test_immutable_revisions_retry_after_later_head_and_rollback_as_new_version(
    tmp_path: Path,
) -> None:
    store = SQLiteConfigurationStore(tmp_path / "state.sqlite3")
    first = make_project()
    second = make_project(revision=2, name="Second")
    rollback = make_project(revision=3, name=first.name)
    assert store.save_project_revision(first, None) is SaveResult.CREATED
    snapshot = make_snapshot(first)
    assert store.save_snapshot(snapshot) is SaveResult.CREATED
    assert store.save_project_revision(second, 1) is SaveResult.CREATED

    assert store.save_project_revision(first, None) is SaveResult.UNCHANGED
    with pytest.raises(ProjectRevisionConflict):
        store.save_project_revision(make_project(name="Changed"), None)
    with pytest.raises(ProjectRevisionConflict):
        store.save_project_revision(make_project(revision=4), 2)
    with pytest.raises(ProjectRevisionConflict):
        store.save_project_revision(make_project(revision=3), 1)

    assert store.save_project_revision(rollback, 2) is SaveResult.CREATED
    assert store.get_latest_project("project.alpha") == rollback
    assert store.get_project_revision("project.alpha", 1) == first
    assert store.get_snapshot("project.alpha", "snapshot.same") == snapshot


def test_snapshots_are_immutable_historical_and_require_exact_stored_project(
    tmp_path: Path,
) -> None:
    store = SQLiteConfigurationStore(tmp_path / "state.sqlite3")
    first = make_project()
    second = make_project(revision=2, name="Second")
    assert store.save_project_revision(first, None) is SaveResult.CREATED
    original = make_snapshot(first)
    assert store.save_snapshot(original) is SaveResult.CREATED
    assert store.save_snapshot(original) is SaveResult.UNCHANGED
    with pytest.raises(SnapshotConflict):
        store.save_snapshot(make_snapshot(first, text="changed"))
    with pytest.raises(ProjectRevisionConflict):
        store.save_snapshot(make_snapshot(make_project(name="not stored")))
    with pytest.raises(ProjectRevisionMissing):
        store.save_snapshot(make_snapshot(second, "snapshot.missing-revision"))

    assert store.save_project_revision(second, 1) is SaveResult.CREATED
    with pytest.raises(SnapshotConflict):
        store.save_snapshot(make_snapshot(second))
    pinned_historical = make_snapshot(first, "snapshot.historical")
    assert store.save_snapshot(pinned_historical) is SaveResult.CREATED
    assert store.get_snapshot("project.alpha", "snapshot.historical") == pinned_historical


def test_stale_competing_writers_have_one_winner(tmp_path: Path) -> None:
    path = tmp_path / "race.sqlite3"
    store_a = SQLiteConfigurationStore(path)
    store_b = SQLiteConfigurationStore(path)
    assert store_a.save_project_revision(make_project(), None) is SaveResult.CREATED
    start = __import__("threading").Barrier(2)

    def write(store: SQLiteConfigurationStore, name: str) -> str:
        start.wait()
        try:
            result = store.save_project_revision(make_project(revision=2, name=name), 1)
            return result.value
        except ProjectRevisionConflict:
            return "conflict"

    with __import__("concurrent.futures").futures.ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda args: write(*args), [(store_a, "A"), (store_b, "B")]))
    assert sorted(outcomes) == ["conflict", "created"]
    head = SQLiteConfigurationStore(path).get_latest_project("project.alpha")
    assert head is not None and head.config_revision == 2
    assert head.name in {"A", "B"}
    assert SQLiteConfigurationStore(path).get_project_revision("project.alpha", 2) == head


def test_failed_reference_write_rolls_back_without_partial_snapshot(tmp_path: Path) -> None:
    store = SQLiteConfigurationStore(tmp_path / "rollback.sqlite3")
    project = make_project()
    assert store.save_project_revision(project, None) is SaveResult.CREATED
    missing = make_snapshot(make_project(revision=2), "snapshot.missing")
    with pytest.raises(ProjectRevisionMissing):
        store.save_snapshot(missing)
    assert store.get_snapshot("project.alpha", "snapshot.missing") is None


def test_database_busy_failure_is_bounded(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite3"
    store = SQLiteConfigurationStore(path, timeout=0.05)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    try:
        with pytest.raises(StorageUnavailable):
            store.save_project_revision(make_project(), None)
    finally:
        blocker.rollback()
        blocker.close()
    assert time.monotonic() - started < 1.0
    assert store.get_latest_project("project.alpha") is None


def test_unavailable_path_and_timeout_values_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(StorageUnavailable):
        SQLiteConfigurationStore(tmp_path)
    for timeout in (0, -1, float("inf"), float("nan"), 31, True):
        with pytest.raises(ValueError):
            SQLiteConfigurationStore(tmp_path / f"timeout-{timeout}.sqlite3", timeout=timeout)


def test_child_exit_around_commit_has_atomic_reopen_visibility(tmp_path: Path) -> None:
    path = tmp_path / "crash.sqlite3"
    SQLiteConfigurationStore(path)
    script = "\n".join(
        (
            "import os",
            "import sqlite3",
            "import sys",
            "from pathlib import Path",
            "import agent_harness.state.sqlite_configuration as implementation",
            "from agent_harness.contracts import ProjectDefinition",
            "from agent_harness.state import SQLiteConfigurationStore",
            "original_connect = sqlite3.connect",
            "mode = sys.argv[2]",
            "class CrashConnection(sqlite3.Connection):",
            "    def commit(self):",
            "        if self.in_transaction:",
            "            if mode == 'before':",
            "                os._exit(71)",
            "            super().commit()",
            "            os._exit(72)",
            "        super().commit()",
            "def connect(*args, **kwargs):",
            "    kwargs['factory'] = CrashConnection",
            "    return original_connect(*args, **kwargs)",
            "implementation.sqlite3.connect = connect",
            "store = SQLiteConfigurationStore(Path(sys.argv[1]))",
            "project = ProjectDefinition(project_id='project.crash', config_revision=1,",
            "    name='Crash', workspace_ref='workspace:crash', project_type='test')",
            "store.save_project_revision(project, None)",
        )
    )

    before = subprocess.run([sys.executable, "-c", script, str(path), "before"], check=False)
    assert before.returncode == 71
    assert SQLiteConfigurationStore(path).get_latest_project("project.crash") is None
    after = subprocess.run([sys.executable, "-c", script, str(path), "after"], check=False)
    assert after.returncode == 72
    persisted = SQLiteConfigurationStore(path).get_latest_project("project.crash")
    assert persisted is not None and persisted.name == "Crash"


def test_unknown_foreign_newer_and_incompatible_schemas_are_not_changed(tmp_path: Path) -> None:
    foreign_path = tmp_path / "foreign.sqlite3"
    connection = sqlite3.connect(foreign_path)
    connection.execute("CREATE TABLE owner_data(value TEXT)")
    connection.execute("INSERT INTO owner_data VALUES ('kept')")
    connection.commit()
    before = connection.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteConfigurationStore(foreign_path)
    connection = sqlite3.connect(foreign_path)
    assert connection.execute("SELECT value FROM owner_data").fetchone() == ("kept",)
    connection.close()

    view_path = tmp_path / "view-only.sqlite3"
    connection = sqlite3.connect(view_path)
    connection.execute("CREATE VIEW foreign_view AS SELECT 1 AS value")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteConfigurationStore(view_path)
    connection = sqlite3.connect(view_path)
    assert connection.execute("SELECT name FROM sqlite_master WHERE type = 'view'").fetchall() == [
        ("foreign_view",)
    ]
    connection.close()

    current_path = tmp_path / "newer.sqlite3"
    SQLiteConfigurationStore(current_path)
    connection = sqlite3.connect(current_path)
    connection.execute("PRAGMA user_version = 99")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteConfigurationStore(current_path)
    connection = sqlite3.connect(current_path)
    assert connection.execute("PRAGMA user_version").fetchone() == (99,)
    connection.close()
    connection = sqlite3.connect(foreign_path)
    assert (
        connection.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == before
    )
    connection.close()


def test_malformed_payloads_mismatched_keys_and_broken_references_fail_closed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "corrupt.sqlite3"
    store = SQLiteConfigurationStore(path)
    project = make_project()
    store.save_project_revision(project, None)
    store.save_snapshot(make_snapshot(project))

    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE project_revisions SET payload = '{bad json' WHERE project_id = ? AND revision = 1",
        ("project.alpha",),
    )
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        store.get_project_revision("project.alpha", 1)
    with pytest.raises(StorageCorruptionError):
        store.get_snapshot("project.alpha", "snapshot.same")

    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE project_revisions SET payload = ? WHERE project_id = ? AND revision = 1",
        (make_project("project.other").model_dump_json(), "project.alpha"),
    )
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        store.get_latest_project("project.alpha")

    extra_path = tmp_path / "extra-object.sqlite3"
    SQLiteConfigurationStore(extra_path)
    connection = sqlite3.connect(extra_path)
    connection.execute("CREATE VIEW unexpected AS SELECT 1")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteConfigurationStore(extra_path)


def test_orphaned_revisions_without_head_are_corruption(tmp_path: Path) -> None:
    path = tmp_path / "orphan.sqlite3"
    store = SQLiteConfigurationStore(path)
    store.save_project_revision(make_project(), None)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("DELETE FROM project_heads WHERE project_id = ?", ("project.alpha",))
    connection.commit()
    connection.close()
    with pytest.raises(StorageCorruptionError):
        store.get_latest_project("project.alpha")
    with pytest.raises(StorageCorruptionError):
        store.list_projects()


def test_scalar_arguments_reject_bool_float_and_invalid_ids(tmp_path: Path) -> None:
    store = SQLiteConfigurationStore(tmp_path / "strict.sqlite3")
    with pytest.raises(ValueError):
        store.get_project_revision("project.alpha", True)
    with pytest.raises(ValueError):
        store.get_project_revision("project.alpha", cast(int, 1.0))
    with pytest.raises(ValueError):
        store.get_latest_project("Project.Alpha")
    with pytest.raises(ValueError):
        store.save_project_revision(make_project(), True)
