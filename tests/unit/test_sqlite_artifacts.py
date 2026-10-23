import hashlib
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ArtifactRecord,
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    RunRecord,
    RunScope,
    TaskRecord,
)
from agent_harness.state import (
    ArtifactContentConflict,
    ArtifactContentSizeError,
    ArtifactHistoryError,
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
    artifact_locator,
    read_verified_artifact,
)

NOW = datetime(2026, 11, 1, 10, tzinfo=UTC)


def record(
    content: bytes = b"artifact\x00bytes",
    *,
    scope: RunScope | None = None,
    artifact_id: str = "artifact.test",
) -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=artifact_id,
        scope=scope or RunScope(project_id="project.test", task_id="task.test", run_id="run.test"),
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="application/octet-stream",
        created_at=NOW,
    )


class FixedHistory:
    def __init__(self, value: ArtifactRecord | None) -> None:
        self.value = value

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        if self.value is not None and self.value.artifact_id == reference.artifact_id:
            return self.value
        return None


def test_save_reopen_empty_binary_and_exact_retry(tmp_path: Path) -> None:
    path = tmp_path / "artifacts.sqlite"
    value = record(b"")
    store = SQLiteArtifactContentStore(path)
    assert store.save_artifact(value, b"").value == "created"
    assert store.save_artifact(value, b"").value == "unchanged"
    reopened = SQLiteArtifactContentStore(path)
    assert reopened.read_artifact(value) == b""

    content = b"binary\x00\xff"
    binary = record(content, artifact_id="artifact.binary")
    assert reopened.save_artifact(binary, content).value == "created"
    assert SQLiteArtifactContentStore(path).read_artifact(binary) == content


def test_scope_identity_and_complete_metadata_conflicts_are_immutable(tmp_path: Path) -> None:
    store = SQLiteArtifactContentStore(tmp_path / "artifacts.sqlite")
    content = b"x"
    original = record(content)
    assert store.save_artifact(original, content).value == "created"
    other_scope = record(
        content, scope=RunScope(project_id="project.test", task_id="task.other", run_id="run.test")
    )
    assert store.save_artifact(other_scope, content).value == "created"
    for scoped_record in (
        record(
            content,
            scope=RunScope(project_id="project.other", task_id="task.test", run_id="run.test"),
        ),
        record(
            content,
            scope=RunScope(project_id="project.test", task_id="task.test", run_id="run.other"),
        ),
    ):
        assert store.save_artifact(scoped_record, content).value == "created"
    changed = original.model_copy(update={"media_type": "text/plain"})
    with pytest.raises(ArtifactContentConflict):
        store.save_artifact(changed, content)
    with pytest.raises(ArtifactContentConflict):
        store.read_artifact(changed)
    assert store.read_artifact(original) == content
    assert store.read_artifact(other_scope) == content


def test_wrong_locator_types_digest_length_and_bounds_rejected_before_write(
    tmp_path: Path,
) -> None:
    path = tmp_path / "artifacts.sqlite"
    store = SQLiteArtifactContentStore(path, max_content_bytes=10)
    content = b"four"
    valid = record(content)
    for bad_locator in ("/tmp/artifact", "https://example.test/a", "harness-artifact:sha256:ABC"):
        with pytest.raises(ValueError):
            store.save_artifact(valid.model_copy(update={"locator": bad_locator}), content)
    with pytest.raises(ValueError):
        store.save_artifact(valid, content[:-1])
    with pytest.raises(ValueError):
        store.save_artifact(valid, b"foux")
    with pytest.raises(TypeError):
        store.save_artifact(valid, bytearray(content))  # type: ignore[arg-type]
    assert store.read_artifact(valid) is None
    bounded = SQLiteArtifactContentStore(tmp_path / "bounded-input.sqlite", max_content_bytes=3)
    with pytest.raises(ValueError):
        bounded.save_artifact(valid, content)


@pytest.mark.parametrize("timeout", (0, 30.1, float("inf"), True))
def test_constructor_rejects_invalid_timeout(tmp_path: Path, timeout: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        SQLiteArtifactContentStore(tmp_path / "bad.sqlite", timeout=timeout)  # type: ignore[arg-type]


@pytest.mark.parametrize("limit", (0, -1, 16_777_217, True, 1.0))
def test_constructor_rejects_invalid_content_bounds(tmp_path: Path, limit: object) -> None:
    with pytest.raises(ValueError):
        SQLiteArtifactContentStore(
            tmp_path / "bad.sqlite",
            max_content_bytes=limit,  # type: ignore[arg-type]
        )


def test_corrupt_blob_type_hash_length_metadata_and_key_detected(tmp_path: Path) -> None:
    cases = ("type", "hash", "length", "metadata", "key")
    for case in cases:
        path = tmp_path / f"{case}.sqlite"
        store = SQLiteArtifactContentStore(path)
        content = b"known"
        value = record(content)
        store.save_artifact(value, content)
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA ignore_check_constraints=ON")
        if case == "type":
            connection.execute(
                "UPDATE artifact_contents SET content='text' WHERE artifact_id=?",
                (value.artifact_id,),
            )
        elif case == "hash":
            connection.execute(
                "UPDATE artifact_contents SET content=? WHERE artifact_id=?",
                (sqlite3.Binary(b"other"), value.artifact_id),
            )
        elif case == "length":
            connection.execute(
                "UPDATE artifact_contents SET content=? WHERE artifact_id=?",
                (sqlite3.Binary(b"bad"), value.artifact_id),
            )
        elif case == "metadata":
            connection.execute(
                "UPDATE artifact_contents SET record_json='{}' WHERE artifact_id=?",
                (value.artifact_id,),
            )
        else:
            connection.execute(
                "UPDATE artifact_contents SET artifact_id='artifact.other' WHERE artifact_id=?",
                (value.artifact_id,),
            )
        connection.commit()
        connection.close()
        with pytest.raises(StorageCorruptionError):
            store.read_artifact(
                value.model_copy(update={"artifact_id": "artifact.other"})
                if case == "key"
                else value
            )


def test_configured_read_bound_is_checked_before_blob_select(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bounded.sqlite"
    value = record(b"large")
    SQLiteArtifactContentStore(path).save_artifact(value, b"large")
    store = SQLiteArtifactContentStore(path, max_content_bytes=2)
    original_connect = sqlite3.connect
    queries: list[str] = []

    class ConnectionProxy:
        def __init__(self, connection: Any) -> None:
            self.connection = connection

        def execute(self, query: str, parameters: tuple[Any, ...] = ()) -> Any:
            queries.append(query)
            return self.connection.execute(query, parameters)

        @property
        def in_transaction(self) -> bool:
            return bool(self.connection.in_transaction)

        def close(self) -> None:
            self.connection.close()

    def connect_proxy(*args: Any, **kwargs: Any) -> ConnectionProxy:
        return ConnectionProxy(original_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", connect_proxy)
    with pytest.raises(ArtifactContentSizeError):
        store.read_artifact(value)
    assert not any("SELECT content FROM artifact_contents" in query for query in queries)


@pytest.mark.parametrize("oversized_field", ("metadata", "content"))
def test_hard_stored_bounds_precede_payload_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, oversized_field: str
) -> None:
    path = tmp_path / f"oversized-{oversized_field}.sqlite"
    value = record(b"x")
    store = SQLiteArtifactContentStore(path)
    store.save_artifact(value, b"x")
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA ignore_check_constraints=ON")
    if oversized_field == "metadata":
        connection.execute(
            "UPDATE artifact_contents SET record_json=? WHERE artifact_id=?",
            ("x" * 16_385, value.artifact_id),
        )
    else:
        connection.execute(
            "UPDATE artifact_contents SET content=? WHERE artifact_id=?",
            (sqlite3.Binary(bytes(16_777_217)), value.artifact_id),
        )
    connection.commit()
    connection.close()
    original_connect = sqlite3.connect
    queries: list[str] = []

    class ConnectionProxy:
        def __init__(self, wrapped: Any) -> None:
            self.wrapped = wrapped

        def execute(self, query: str, parameters: tuple[Any, ...] = ()) -> Any:
            queries.append(query)
            return self.wrapped.execute(query, parameters)

        @property
        def in_transaction(self) -> bool:
            return bool(self.wrapped.in_transaction)

        def close(self) -> None:
            self.wrapped.close()

    def connect_proxy(*args: Any, **kwargs: Any) -> ConnectionProxy:
        return ConnectionProxy(original_connect(*args, **kwargs))

    monkeypatch.setattr(sqlite3, "connect", connect_proxy)
    with pytest.raises(StorageCorruptionError):
        store.read_artifact(value)
    assert not any("SELECT record_json FROM" in query for query in queries)
    assert not any("SELECT content FROM" in query for query in queries)


def test_history_resolves_prior_run_and_verifies_untrusted_content_port(tmp_path: Path) -> None:
    project = ProjectDefinition(
        project_id="project.test",
        config_revision=1,
        name="Project",
        workspace_ref="workspace:test",
        project_type="test",
        enabled_role_ids=("role.test",),
        enabled_agent_ids=("agent.test",),
    )
    role = RoleDefinition(role_id="role.test", revision=1, name="Role")
    profile = AccountProfile(
        profile_id="profile.test", revision=1, name="Profile", provider_id="provider.test"
    )
    agent = AgentDefinition(
        agent_id="agent.test",
        revision=1,
        name="Agent",
        role_id="role.test",
        role_revision=1,
        provider_id="provider.test",
        profile_id="profile.test",
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.test",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Test"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )
    scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.prior")
    value = record(b"prior", scope=scope)
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id="task.test",
            project_id="project.test",
            snapshot_id="snapshot.test",
            goal="Test artifact history",
            created_at=NOW,
            updated_at=NOW,
        ),
        run=RunRecord(
            scope=scope,
            snapshot_id="snapshot.test",
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        ),
        artifacts=(value,),
    )
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    history = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    from agent_harness.state import ExecutionWriteRequest

    history.write_run_bundle(ExecutionWriteRequest(write_id="write.test", bundle=bundle))
    content_store = SQLiteArtifactContentStore(tmp_path / "artifact-content.sqlite")
    content_store.save_artifact(value, b"prior")
    reference = ArtifactReference(artifact_id=value.artifact_id, scope=scope)
    assert read_verified_artifact(reference, history, content_store) == b"prior"
    with pytest.raises(ArtifactHistoryError):
        read_verified_artifact(
            ArtifactReference(artifact_id="artifact.missing", scope=scope), history, content_store
        )
    mismatched_history = FixedHistory(
        record(
            b"prior",
            scope=RunScope(project_id="project.other", task_id="task.test", run_id="run.prior"),
        )
    )
    with pytest.raises(ArtifactHistoryError):
        read_verified_artifact(reference, mismatched_history, content_store)

    class DishonestPort:
        def read_artifact(self, record: ArtifactRecord) -> bytes:
            return b"wrong"

    with pytest.raises(StorageCorruptionError):
        read_verified_artifact(reference, history, DishonestPort())  # type: ignore[arg-type]


def test_foreign_newer_and_modified_schema_refused(tmp_path: Path) -> None:
    foreign = tmp_path / "foreign.sqlite"
    connection = sqlite3.connect(foreign)
    connection.execute("CREATE TABLE foreign_data(value TEXT)")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(foreign)

    newer = tmp_path / "newer.sqlite"
    SQLiteArtifactContentStore(newer)
    connection = sqlite3.connect(newer)
    connection.execute("PRAGMA user_version=2")
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(newer)

    modified = tmp_path / "modified.sqlite"
    SQLiteArtifactContentStore(modified)
    connection = sqlite3.connect(modified)
    connection.execute(
        "CREATE TRIGGER unexpected AFTER INSERT ON artifact_contents BEGIN SELECT 1; END"
    )
    connection.commit()
    connection.close()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(modified)


def test_concurrent_first_open_and_identical_or_conflicting_writers(tmp_path: Path) -> None:
    path = tmp_path / "concurrent.sqlite"
    barrier = Barrier(2)

    def open_store() -> SQLiteArtifactContentStore:
        barrier.wait(timeout=5)
        return SQLiteArtifactContentStore(path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        stores = list(pool.map(lambda _: open_store(), range(2)))
    value = record(b"one")
    barrier = Barrier(2)

    def save(store: SQLiteArtifactContentStore) -> str:
        barrier.wait(timeout=5)
        return store.save_artifact(value, b"one").value

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, stores)) == ["created", "unchanged"]
    barrier = Barrier(2)

    def conflicting_save(args: tuple[SQLiteArtifactContentStore, bytes]) -> str:
        store, content = args
        barrier.wait(timeout=5)
        try:
            return store.save_artifact(record(content, artifact_id="artifact.race"), content).value
        except ArtifactContentConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(conflicting_save, ((stores[0], b"two"), (stores[1], b"tri"))))
    assert outcomes.count("created") == 1
    assert outcomes.count("conflict") == 1


def test_busy_and_full_errors_are_sanitized(tmp_path: Path) -> None:
    path = tmp_path / "busy.sqlite"
    store = SQLiteArtifactContentStore(path, timeout=0.05)
    blocker = sqlite3.connect(path, isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    with pytest.raises(StorageUnavailable):
        store.save_artifact(record(b"x"), b"x")
    blocker.rollback()
    blocker.close()
    error = sqlite3.OperationalError("database or disk is full")
    with pytest.raises(StorageUnavailable) as caught:
        store._raise_database_error(error)
    assert str(error) not in str(caught.value)
    full_path = tmp_path / "full.sqlite"
    connection = sqlite3.connect(full_path)
    connection.execute("PRAGMA page_size=512")
    connection.execute("CREATE TABLE pages(payload BLOB NOT NULL)")
    connection.execute("PRAGMA max_page_count=2")
    with pytest.raises(sqlite3.OperationalError) as full_error:
        for _ in range(100):
            connection.execute("INSERT INTO pages(payload) VALUES (?)", (bytes(512),))
            connection.commit()
    connection.close()
    assert full_error.value.sqlite_errorcode is not None
    assert full_error.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL
    with pytest.raises(StorageUnavailable) as caught_full:
        store._raise_database_error(full_error.value)
    assert str(full_error.value) not in str(caught_full.value)


@pytest.mark.parametrize(("exit_mode", "expected_present"), (("before", False), ("after", True)))
def test_process_exit_at_commit_boundary(
    tmp_path: Path, exit_mode: str, expected_present: bool
) -> None:
    path = tmp_path / "crash.sqlite"
    value = record(b"commit")
    store = SQLiteArtifactContentStore(path)
    child = r"""
import os, sqlite3, sys
from pathlib import Path
from agent_harness.state import SQLiteArtifactContentStore
class ExitConnection(sqlite3.Connection):
    def commit(self):
        if sys.argv[2] == "before":
            os._exit(71)
        super().commit()
        os._exit(72)
original = sqlite3.connect
def connect(*args, **kwargs):
    kwargs["factory"] = ExitConnection
    return original(*args, **kwargs)
sqlite3.connect = connect
store = SQLiteArtifactContentStore(Path(sys.argv[1]))
record = __import__("json").loads(sys.argv[3])
from agent_harness.contracts import ArtifactRecord
store.save_artifact(ArtifactRecord.model_validate(record), b"commit")
"""
    result = subprocess.run(
        [sys.executable, "-c", child, str(path), exit_mode, value.model_dump_json()],
        timeout=15,
        check=False,
    )
    if exit_mode == "before":
        assert result.returncode == 71
        assert store.read_artifact(value) is None
        return
    assert result.returncode == 72
    found = SQLiteArtifactContentStore(path).read_artifact(value)
    assert found == b"commit" if expected_present else found is None
