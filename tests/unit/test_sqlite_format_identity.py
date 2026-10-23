import hashlib
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fixture_task_specs import LedgerAdapter, make_spec, run_spec

from agent_harness.contracts import ArtifactRecord, RunScope
from agent_harness.core import OfflineRunDriver
from agent_harness.state import (
    SQLiteArtifactContentStore,
    SQLiteTaskStore,
    UnsupportedStorageFormat,
    artifact_locator,
)

_FORMER_ARTIFACT_APPLICATION_ID = 1096111175
_CURRENT_ARTIFACT_APPLICATION_ID = 1096111176
_TASK_APPLICATION_ID = 1096111177
_TASK_GRAPH_APPLICATION_ID = 1096111178


def artifact(content: bytes = b"format identity") -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id="artifact.identity",
        scope=RunScope(
            project_id="project.identity", task_id="task.identity", run_id="run.identity"
        ),
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="application/octet-stream",
        created_at=datetime(2026, 10, 23, tzinfo=UTC),
    )


def application_id(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute("PRAGMA application_id").fetchone()[0])
    finally:
        connection.close()


def test_actual_application_headers_are_unique_across_owned_databases(tmp_path: Path) -> None:
    root = tmp_path / "offline-state"
    root.mkdir()
    driver = OfflineRunDriver(root, fixture_test_only=True)
    artifact_store_path = tmp_path / "artifact-content.sqlite"
    SQLiteArtifactContentStore(artifact_store_path)
    task_store_path = root / "tasks.sqlite"
    SQLiteTaskStore(task_store_path, driver.configuration_store, driver.execution_store)

    paths = {
        "configuration": root / "configuration.sqlite",
        "execution": root / "execution.sqlite",
        "invocation": root / "invocations.sqlite",
        "graph": root / "graph.sqlite",
        "artifact": artifact_store_path,
        "task": task_store_path,
    }
    headers = {name: application_id(path) for name, path in paths.items()}

    assert headers["artifact"] == _CURRENT_ARTIFACT_APPLICATION_ID
    assert headers["task"] == _TASK_APPLICATION_ID
    assert len(set(headers.values())) == 6


def test_graph_database_is_rejected_as_artifact_without_mutation(tmp_path: Path) -> None:
    root = tmp_path / "offline-state"
    root.mkdir()
    OfflineRunDriver(root, fixture_test_only=True)
    graph_path = root / "graph.sqlite"
    before = graph_path.read_bytes()
    before_id = application_id(graph_path)

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(graph_path)

    assert graph_path.read_bytes() == before
    assert application_id(graph_path) == before_id


def test_artifact_database_is_rejected_as_offline_graph_without_mutation(tmp_path: Path) -> None:
    artifact_path = tmp_path / "artifact-content.sqlite"
    content = b"retained artifact row"
    value = artifact(content)
    store = SQLiteArtifactContentStore(artifact_path)
    store.save_artifact(value, content)

    root = tmp_path / "offline-state"
    root.mkdir()
    graph_path = root / "graph.sqlite"
    shutil.copyfile(artifact_path, graph_path)
    before = graph_path.read_bytes()
    before_id = application_id(graph_path)

    with pytest.raises(UnsupportedStorageFormat):
        OfflineRunDriver(root, fixture_test_only=True)

    assert graph_path.read_bytes() == before
    assert application_id(graph_path) == before_id == _CURRENT_ARTIFACT_APPLICATION_ID
    connection = sqlite3.connect(graph_path)
    try:
        assert connection.execute("SELECT COUNT(*) FROM artifact_contents").fetchone()[0] == 1
    finally:
        connection.close()


def test_former_artifact_identity_is_rejected_without_migration_or_repair(
    tmp_path: Path,
) -> None:
    path = tmp_path / "former-artifact.sqlite"
    existing_store = SQLiteArtifactContentStore(path)
    connection = sqlite3.connect(path)
    connection.execute(f"PRAGMA application_id={_FORMER_ARTIFACT_APPLICATION_ID}")
    connection.commit()
    connection.close()
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(path)
    with pytest.raises(UnsupportedStorageFormat):
        existing_store.read_artifact(artifact())

    assert path.read_bytes() == before
    assert application_id(path) == _FORMER_ARTIFACT_APPLICATION_ID


def test_corrected_artifact_schema_stays_version_one(tmp_path: Path) -> None:
    path = tmp_path / "artifact-content.sqlite"
    SQLiteArtifactContentStore(path)
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA application_id").fetchone()[0] == (
            _CURRENT_ARTIFACT_APPLICATION_ID
        )
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    finally:
        connection.close()


def test_task_graph_header_is_unique_across_every_database_the_runner_owns(
    tmp_path: Path,
) -> None:
    root = tmp_path / "runner-state"
    root.mkdir()
    assert run_spec(make_spec(), root, LedgerAdapter()).status == "CLOSED"

    paths = {
        "configuration": root / "configuration.sqlite",
        "execution": root / "execution.sqlite",
        "invocation": root / "invocations.sqlite",
        "graph": root / "graph.sqlite",
        "artifact": root / "artifacts.sqlite",
        "task": root / "tasks.sqlite",
        "task_graph": root / "task_graph.sqlite",
    }
    headers = {name: application_id(path) for name, path in paths.items()}

    assert headers["graph"] == 1096111175
    assert headers["task_graph"] == _TASK_GRAPH_APPLICATION_ID
    assert len(set(headers.values())) == 7
    connection = sqlite3.connect(paths["task_graph"])
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        metadata = dict(connection.execute("SELECT key, value FROM metadata").fetchall())
    finally:
        connection.close()
    assert metadata == {
        "format_id": "agent-harness-fixture-task-graph",
        "format_version": "1",
    }


def test_task_graph_database_is_rejected_as_the_bridge_graph_without_mutation(
    tmp_path: Path,
) -> None:
    source = tmp_path / "runner-state"
    source.mkdir()
    run_spec(make_spec(), source, LedgerAdapter())
    root = tmp_path / "offline-state"
    root.mkdir()
    graph_path = root / "graph.sqlite"
    shutil.copyfile(source / "task_graph.sqlite", graph_path)
    before = graph_path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        OfflineRunDriver(root, fixture_test_only=True)

    assert graph_path.read_bytes() == before
    assert application_id(graph_path) == _TASK_GRAPH_APPLICATION_ID


@pytest.mark.parametrize("donor", ["graph.sqlite", "artifacts.sqlite", "tasks.sqlite"])
def test_other_owned_databases_are_rejected_as_the_task_graph_without_mutation(
    tmp_path: Path, donor: str
) -> None:
    source = tmp_path / "runner-state"
    source.mkdir()
    run_spec(make_spec(), source, LedgerAdapter())
    root = tmp_path / "target-state"
    root.mkdir()
    slot = root / "task_graph.sqlite"
    shutil.copyfile(source / donor, slot)
    before = slot.read_bytes()
    donor_id = application_id(slot)

    with pytest.raises(UnsupportedStorageFormat):
        run_spec(make_spec(), root, LedgerAdapter())

    assert slot.read_bytes() == before
    assert application_id(slot) == donor_id != _TASK_GRAPH_APPLICATION_ID
