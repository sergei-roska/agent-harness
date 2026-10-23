import hashlib
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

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
