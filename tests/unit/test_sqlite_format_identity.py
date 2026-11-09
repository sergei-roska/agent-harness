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
    SQLiteFixtureSubmissionStore,
    SQLiteProductTaskCancellationStore,
    SQLiteRuntimeControlStore,
    SQLiteTaskStore,
    UnsupportedStorageFormat,
    artifact_locator,
)
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)

_FORMER_ARTIFACT_APPLICATION_ID = 1096111175
_CURRENT_ARTIFACT_APPLICATION_ID = 1096111176
_TASK_APPLICATION_ID = 1096111177
_TASK_GRAPH_APPLICATION_ID = 1096111178
_RUNTIME_CONTROL_APPLICATION_ID = 1096111179
_SUBMISSION_APPLICATION_ID = 1096111180
_DISPATCH_INTENT_APPLICATION_ID = 1096111181
_DISPATCH_OBSERVATION_APPLICATION_ID = 1096111182
_CANCELLATION_APPLICATION_ID = 1096111183
_PRODUCT_TASK_CANCELLATION_APPLICATION_ID = 1096111187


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
    runtime_control_path = root / "runtime-control.sqlite"
    SQLiteRuntimeControlStore(runtime_control_path, "runtime.identity")
    submission_path = root / "submissions.sqlite"
    SQLiteFixtureSubmissionStore(submission_path, "runtime.identity")
    dispatch_intent_path = root / "dispatch-intents.sqlite"
    SQLiteFixtureDispatchIntentStore(dispatch_intent_path, "runtime.identity")
    dispatch_observation_path = root / "dispatch-observations.sqlite"
    SQLiteFixtureDispatchObservationStore(dispatch_observation_path, "runtime.identity")
    cancellation_path = root / "cancellations.sqlite"
    SQLiteFixtureCancellationStore(cancellation_path, "runtime.identity")
    product_cancellation_path = root / "product-task-cancellations.sqlite"
    SQLiteProductTaskCancellationStore.initialize(product_cancellation_path)

    paths = {
        "configuration": root / "configuration.sqlite",
        "execution": root / "execution.sqlite",
        "invocation": root / "invocations.sqlite",
        "graph": root / "graph.sqlite",
        "artifact": artifact_store_path,
        "task": task_store_path,
        "runtime_control": runtime_control_path,
        "submissions": submission_path,
        "dispatch_intents": dispatch_intent_path,
        "dispatch_observations": dispatch_observation_path,
        "cancellations": cancellation_path,
        "product_task_cancellations": product_cancellation_path,
    }
    headers = {name: application_id(path) for name, path in paths.items()}

    assert headers["artifact"] == _CURRENT_ARTIFACT_APPLICATION_ID
    assert headers["task"] == _TASK_APPLICATION_ID
    assert headers["runtime_control"] == _RUNTIME_CONTROL_APPLICATION_ID
    assert headers["submissions"] == _SUBMISSION_APPLICATION_ID
    assert headers["dispatch_intents"] == _DISPATCH_INTENT_APPLICATION_ID
    assert headers["dispatch_observations"] == _DISPATCH_OBSERVATION_APPLICATION_ID
    assert headers["cancellations"] == _CANCELLATION_APPLICATION_ID
    assert headers["product_task_cancellations"] == _PRODUCT_TASK_CANCELLATION_APPLICATION_ID
    assert len(set(headers.values())) == 12


def test_product_task_cancellation_store_is_distinct_from_fixture_cancellations(
    tmp_path: Path,
) -> None:
    fixture_path = tmp_path / "fixture-cancellations.sqlite"
    SQLiteFixtureCancellationStore(fixture_path, "runtime.identity")
    fixture_before = fixture_path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProductTaskCancellationStore.initialize(fixture_path)

    assert fixture_path.read_bytes() == fixture_before

    product_path = tmp_path / "product-cancellations.sqlite"
    SQLiteProductTaskCancellationStore.initialize(product_path)
    product_before = product_path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(product_path, "runtime.identity")

    assert product_path.read_bytes() == product_before


def test_dispatch_intent_database_is_refused_by_submission_catalog_without_mutation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "dispatch-intents.sqlite"
    SQLiteFixtureDispatchIntentStore(path, "runtime.identity")
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureSubmissionStore(path, "runtime.identity")

    assert path.read_bytes() == before
    assert application_id(path) == _DISPATCH_INTENT_APPLICATION_ID


def test_dispatch_observation_database_is_refused_by_intent_catalog_without_mutation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "dispatch-observations.sqlite"
    SQLiteFixtureDispatchObservationStore(path, "runtime.identity")
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(path, "runtime.identity")

    assert path.read_bytes() == before
    assert application_id(path) == _DISPATCH_OBSERVATION_APPLICATION_ID


def test_cancellation_store_and_every_other_fixture_store_refuse_each_other_without_mutation(
    tmp_path: Path,
) -> None:
    cancellations = tmp_path / "cancellations.sqlite"
    SQLiteFixtureCancellationStore(cancellations, "runtime.identity")
    submissions = tmp_path / "submissions.sqlite"
    SQLiteFixtureSubmissionStore(submissions, "runtime.identity")
    intents = tmp_path / "dispatch-intents.sqlite"
    SQLiteFixtureDispatchIntentStore(intents, "runtime.identity")
    observations = tmp_path / "dispatch-observations.sqlite"
    SQLiteFixtureDispatchObservationStore(observations, "runtime.identity")
    control = tmp_path / "runtime-control.sqlite"
    SQLiteRuntimeControlStore(control, "runtime.identity")
    before = {path: path.read_bytes() for path in (cancellations, submissions, intents)}

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(submissions, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(intents, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(observations, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(control, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureSubmissionStore(cancellations, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchIntentStore(cancellations, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureDispatchObservationStore(cancellations, "runtime.identity")
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(cancellations, "runtime.identity")

    assert {path: path.read_bytes() for path in before} == before
    assert application_id(cancellations) == _CANCELLATION_APPLICATION_ID


@pytest.mark.parametrize(
    "donor",
    [
        "configuration.sqlite",
        "execution.sqlite",
        "invocations.sqlite",
        "graph.sqlite",
        "artifacts.sqlite",
        "tasks.sqlite",
        "task_graph.sqlite",
    ],
)
def test_every_task_format_is_rejected_as_the_cancellation_store_without_mutation(
    tmp_path: Path, donor: str
) -> None:
    source = tmp_path / "donor-state"
    source.mkdir()
    assert run_spec(make_spec(), source, LedgerAdapter()).status == "CLOSED"
    target = tmp_path / "cancellations.sqlite"
    shutil.copyfile(source / donor, target)
    before = target.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteFixtureCancellationStore(target, "runtime.identity")

    assert target.read_bytes() == before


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
    runtime_control_path = root / "runtime-control.sqlite"
    SQLiteRuntimeControlStore(runtime_control_path, "runtime.identity")

    paths = {
        "configuration": root / "configuration.sqlite",
        "execution": root / "execution.sqlite",
        "invocation": root / "invocations.sqlite",
        "graph": root / "graph.sqlite",
        "artifact": root / "artifacts.sqlite",
        "task": root / "tasks.sqlite",
        "task_graph": root / "task_graph.sqlite",
        "runtime_control": runtime_control_path,
    }
    headers = {name: application_id(path) for name, path in paths.items()}

    assert headers["graph"] == 1096111175
    assert headers["task_graph"] == _TASK_GRAPH_APPLICATION_ID
    assert headers["runtime_control"] == _RUNTIME_CONTROL_APPLICATION_ID
    assert len(set(headers.values())) == 8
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


def test_runtime_control_database_is_rejected_by_other_store_without_mutation(
    tmp_path: Path,
) -> None:
    runtime_path = tmp_path / "runtime-control.sqlite"
    SQLiteRuntimeControlStore(runtime_path, "runtime.identity")
    before = runtime_path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteArtifactContentStore(runtime_path)

    assert runtime_path.read_bytes() == before
    assert application_id(runtime_path) == _RUNTIME_CONTROL_APPLICATION_ID


def test_submission_catalog_is_rejected_by_other_store_without_mutation(
    tmp_path: Path,
) -> None:
    submission_path = tmp_path / "submissions.sqlite"
    SQLiteFixtureSubmissionStore(submission_path, "runtime.identity")
    before = submission_path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(submission_path, "runtime.identity")

    assert submission_path.read_bytes() == before
    assert application_id(submission_path) == _SUBMISSION_APPLICATION_ID


@pytest.mark.parametrize("kind", ["foreign", "newer", "partial"])
def test_runtime_control_refuses_foreign_newer_and_partial_files_without_mutation(
    tmp_path: Path, kind: str
) -> None:
    path = tmp_path / f"{kind}.sqlite"
    db = sqlite3.connect(path)
    if kind == "foreign":
        db.execute("PRAGMA application_id=1096111178")
        db.execute("PRAGMA user_version=1")
    elif kind == "newer":
        db.execute(f"PRAGMA application_id={_RUNTIME_CONTROL_APPLICATION_ID}")
        db.execute("PRAGMA user_version=2")
    else:
        db.execute("CREATE TABLE partial (value TEXT)")
    db.commit()
    db.close()
    before = path.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(path, "runtime.identity")

    assert path.read_bytes() == before


def test_runtime_control_refuses_symlink_without_touching_target(tmp_path: Path) -> None:
    target = tmp_path / "target.sqlite"
    target.write_bytes(b"caller-owned")
    link = tmp_path / "runtime.sqlite"
    link.symlink_to(target)
    before = target.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(link, "runtime.identity")

    assert target.read_bytes() == before


@pytest.mark.parametrize(
    "donor",
    [
        "configuration.sqlite",
        "execution.sqlite",
        "invocations.sqlite",
        "graph.sqlite",
        "artifacts.sqlite",
        "tasks.sqlite",
        "task_graph.sqlite",
    ],
)
def test_every_other_owned_format_is_rejected_as_runtime_control_without_mutation(
    tmp_path: Path, donor: str
) -> None:
    source = tmp_path / "donor-state"
    source.mkdir()
    assert run_spec(make_spec(), source, LedgerAdapter()).status == "CLOSED"
    target = tmp_path / "runtime-control.sqlite"
    shutil.copyfile(source / donor, target)
    before = target.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteRuntimeControlStore(target, "runtime.identity")

    assert target.read_bytes() == before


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
