import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from typing import Literal

import pytest

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    ActionRecord,
    AgentDefinition,
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.execution import AttemptReconciliation
from agent_harness.state import (
    ArtifactHistoryError,
    ExecutionStoreConflict,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    StorageCorruptionError,
    StorageUnavailable,
    StoredExecutionBundle,
    UnsupportedStorageFormat,
)

NOW = datetime(2026, 11, 1, 10, tzinfo=UTC)


def snapshot(project_id: str, snapshot_id: str = "snapshot.test") -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=project_id,
        config_revision=1,
        name="Test project",
        workspace_ref="workspace:test",
        project_type="test",
        enabled_role_ids=("role.test",),
        enabled_agent_ids=("agent.test",),
    )
    role = RoleDefinition(role_id="role.test", revision=1, name="Test Role")
    profile = AccountProfile(
        profile_id="profile.test", revision=1, name="Test Profile", provider_id="provider.test"
    )
    agent = AgentDefinition(
        agent_id="agent.test",
        revision=1,
        name="Test Agent",
        role_id=role.role_id,
        role_revision=1,
        provider_id=profile.provider_id,
        profile_id=profile.profile_id,
    )
    return ConfigurationSnapshot(
        snapshot_id=snapshot_id,
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Test only."
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def bundle(
    snap: ConfigurationSnapshot,
    task_id: str = "task.test",
    run_id: str = "run.test",
    *,
    artifacts: tuple[ArtifactRecord, ...] = (),
    refs: tuple[ArtifactReference, ...] = (),
) -> ExecutionBundle:
    scope = RunScope(project_id=snap.project.project_id, task_id=task_id, run_id=run_id)
    return ExecutionBundle(
        snapshot=snap,
        task=TaskRecord(
            task_id=task_id,
            project_id=snap.project.project_id,
            snapshot_id=snap.snapshot_id,
            goal="Test storage.",
            created_at=NOW,
            updated_at=NOW,
            result_artifact_refs=refs,
        ),
        run=RunRecord(
            scope=scope,
            snapshot_id=snap.snapshot_id,
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        ),
        artifacts=artifacts,
    )


def stores(tmp_path: Path) -> tuple[SQLiteConfigurationStore, SQLiteExecutionStore]:
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    return config, execution


def save_snapshot(config: SQLiteConfigurationStore, snap: ConfigurationSnapshot) -> None:
    config.save_project_revision(snap.project, None)
    config.save_snapshot(snap)


def request(
    value: ExecutionBundle, write_id: str = "write.test", expected: int | None = None
) -> ExecutionWriteRequest:
    return ExecutionWriteRequest(write_id=write_id, bundle=value, expected_revision=expected)


def bundle_with_action(
    snap: ConfigurationSnapshot,
    outcome: Literal["PLANNED", "DISPATCHED", "SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"],
) -> ExecutionBundle:
    scope = RunScope(project_id=snap.project.project_id, task_id="task.action", run_id="run.action")
    step = StepRecord(
        step_id="step.action",
        scope=scope,
        description="Run action",
        agent_id="agent.test",
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.action",
        scope=scope,
        step_id=step.step_id,
        agent_id="agent.test",
        provider_id="provider.test",
        profile_id="profile.test",
        attempt_number=1,
        outcome="RUNNING",
        created_at=NOW,
        updated_at=NOW,
        started_at=NOW,
    )
    intent = ActionIntent(
        action_id="action.test",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id="agent.test",
        snapshot_id=snap.snapshot_id,
        operation="write",
        target="fixture",
        arguments_json="{}",
    )
    action = ActionRecord(
        intent=intent,
        outcome=outcome,
        created_at=NOW,
        updated_at=NOW,
        dispatched_at=NOW,
        finished_at=NOW if outcome in {"SUCCEEDED", "FAILED", "CANCELLED"} else None,
    )
    return ExecutionBundle.model_validate(
        bundle(snap, "task.action", "run.action").model_dump()
        | {"steps": (step,), "attempts": (attempt,), "actions": (action,)}
    )


def bundle_with_attempt_history(
    snap: ConfigurationSnapshot,
    *,
    outcomes: tuple[
        Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"], ...
    ] = ("PENDING",),
) -> ExecutionBundle:
    scope = RunScope(
        project_id=snap.project.project_id, task_id="task.history", run_id="run.history"
    )
    step = StepRecord(
        step_id="step.history",
        scope=scope,
        description="Run work",
        agent_id="agent.test",
        created_at=NOW,
        updated_at=NOW,
    )
    attempts = tuple(
        AttemptRecord(
            attempt_id=f"attempt.history.{index}",
            scope=scope,
            step_id=step.step_id,
            agent_id="agent.test",
            provider_id="provider.test",
            profile_id="profile.test",
            attempt_number=index,
            outcome=outcome,
            created_at=NOW,
            updated_at=NOW,
            started_at=NOW if outcome in {"RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"} else None,
            finished_at=NOW if outcome in {"SUCCEEDED", "FAILED", "CANCELLED"} else None,
        )
        for index, outcome in enumerate(outcomes, start=1)
    )
    return ExecutionBundle.model_validate(
        bundle(snap, "task.history", "run.history").model_dump()
        | {"steps": (step,), "attempts": attempts}
    )


def test_reopen_scoped_heads_and_artifacts_do_not_leak(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    a = snapshot("project.alpha")
    b = snapshot("project.beta")
    save_snapshot(config, a)
    save_snapshot(config, b)
    artifact_a = ArtifactRecord(
        artifact_id="artifact.same",
        scope=RunScope(project_id="project.alpha", task_id="task.same", run_id="run.same"),
        locator="artifact:a",
        content_sha256="a" * 64,
        byte_count=1,
        created_at=NOW,
    )
    artifact_b = artifact_a.model_copy(
        update={
            "scope": RunScope(project_id="project.beta", task_id="task.same", run_id="run.same"),
            "locator": "artifact:b",
        }
    )
    store.write_run_bundle(
        request(bundle(a, "task.same", "run.same", artifacts=(artifact_a,)), "write.a")
    )
    store.write_run_bundle(
        request(bundle(b, "task.same", "run.same", artifacts=(artifact_b,)), "write.b")
    )
    reopened = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    reopened_run = reopened.get_run_bundle(artifact_a.scope)
    assert reopened_run is not None
    assert reopened_run.bundle.artifacts == (artifact_a,)
    assert (
        reopened.get_artifact(
            ArtifactReference(artifact_id="artifact.same", scope=artifact_a.scope)
        )
        == artifact_a
    )
    assert (
        reopened.get_artifact(
            ArtifactReference(artifact_id="artifact.same", scope=artifact_b.scope)
        )
        == artifact_b
    )
    assert (
        reopened.get_run_bundle(
            RunScope(project_id="project.none", task_id="task.same", run_id="run.same")
        )
        is None
    )


def test_exact_replay_after_later_revision_and_conflicts(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    first = request(bundle(snap), "write.first")
    original = store.write_run_bundle(first)
    changed = bundle(snap, run_id="run.test")
    second = request(changed, "write.second", 1)
    store.write_run_bundle(second)
    assert store.write_run_bundle(first) == original
    changed_request = request(
        bundle(snap, task_id="task.test", run_id="run.test").model_copy(
            update={"task": bundle(snap).task.model_copy(update={"goal": "Changed goal."})}
        ),
        "write.first",
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(changed_request)
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(bundle(snap), "write.first", 3))
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(bundle(snap), "write.gap", 4))
    head = store.get_run_bundle(first.bundle.run.scope)
    assert head is not None
    assert head.storage_revision == 2


def test_prior_run_artifact_is_required_before_atomic_new_write(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    prior_scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.prior")
    reference = ArtifactReference(artifact_id="artifact.prior", scope=prior_scope)
    current = bundle(snap, "task.test", "run.current", refs=(reference,))
    with pytest.raises(ArtifactHistoryError):
        store.write_run_bundle(request(current))
    assert store.get_run_bundle(current.run.scope) is None
    artifact = ArtifactRecord(
        artifact_id="artifact.prior",
        scope=prior_scope,
        locator="artifact:prior",
        content_sha256="b" * 64,
        byte_count=2,
        created_at=NOW,
    )
    prior = bundle(snap, "task.test", "run.prior", artifacts=(artifact,))
    store.write_run_bundle(request(prior, "write.prior"))
    assert store.write_run_bundle(request(current, "write.current")).stored.bundle == current


def test_read_rejects_task_reference_to_deleted_prior_run(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    prior_scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.prior")
    artifact = ArtifactRecord(
        artifact_id="artifact.prior",
        scope=prior_scope,
        locator="artifact:prior",
        content_sha256="b" * 64,
        byte_count=2,
        created_at=NOW,
    )
    store.write_run_bundle(request(bundle(snap, "task.test", "run.prior", artifacts=(artifact,))))
    reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=prior_scope)
    current = bundle(snap, "task.test", "run.current", refs=(reference,))
    store.write_run_bundle(request(current, "write.current"))
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "DELETE FROM run_heads WHERE project_id=? AND task_id=? AND run_id=?",
            (prior_scope.project_id, prior_scope.task_id, prior_scope.run_id),
        )
        connection.execute(
            "DELETE FROM write_receipts WHERE project_id=? AND task_id=? AND run_id=?",
            (prior_scope.project_id, prior_scope.task_id, prior_scope.run_id),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(current.run.scope)


def test_read_validates_references_in_retained_older_revisions(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    prior_scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.prior")
    artifact = ArtifactRecord(
        artifact_id="artifact.prior",
        scope=prior_scope,
        locator="artifact:prior",
        content_sha256="b" * 64,
        byte_count=2,
        created_at=NOW,
    )
    store.write_run_bundle(request(bundle(snap, "task.test", "run.prior", artifacts=(artifact,))))
    reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=prior_scope)
    referenced = bundle(snap, "task.test", "run.current", refs=(reference,))
    store.write_run_bundle(request(referenced, "write.referenced"))
    current = bundle(snap, "task.test", "run.current")
    store.write_run_bundle(request(current, "write.dropped", 1))
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute(
            "DELETE FROM run_heads WHERE project_id=? AND task_id=? AND run_id=?",
            (prior_scope.project_id, prior_scope.task_id, prior_scope.run_id),
        )
        connection.execute(
            "DELETE FROM write_receipts WHERE project_id=? AND task_id=? AND run_id=?",
            (prior_scope.project_id, prior_scope.task_id, prior_scope.run_id),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(current.run.scope)


def test_foreign_and_newer_database_format_is_not_mutated(tmp_path: Path) -> None:
    path = tmp_path / "foreign.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE unrelated(value TEXT)")
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    before = path.read_bytes()
    from agent_harness.state import UnsupportedStorageFormat

    with pytest.raises(UnsupportedStorageFormat):
        SQLiteExecutionStore(path, config)
    assert path.read_bytes() == before


def test_invalid_payload_and_dangling_head_are_corruption(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle(snap)
    store.write_run_bundle(request(value))
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute("UPDATE write_receipts SET receipt_json='{}'")
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(value.run.scope)


def test_head_pointing_to_missing_receipt_is_corruption(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle(snap)
    store.write_run_bundle(request(value))
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("UPDATE run_heads SET write_id='write.missing'")
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(value.run.scope)


def test_exact_replay_rejects_orphan_receipt_history(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    write_request = request(bundle(snap))
    store.write_run_bundle(write_request)
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("DELETE FROM run_heads")
    with pytest.raises(StorageCorruptionError):
        store.write_run_bundle(write_request)


def test_read_rejects_valid_receipts_that_change_pinned_snapshot(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle(snap)
    store.write_run_bundle(request(value, "write.first"))
    store.write_run_bundle(request(value, "write.second", 1))
    changed_snapshot = snap.model_copy(
        update={
            "global_instructions": snap.global_instructions.model_copy(
                update={"text": "Changed immutable snapshot content."}
            )
        }
    )
    changed_bundle = bundle(changed_snapshot)
    changed_request = request(changed_bundle, "write.second", 1)
    changed_receipt = ExecutionWriteReceipt(
        write_id="write.second",
        stored=StoredExecutionBundle(storage_revision=2, bundle=changed_bundle),
        committed_at=NOW,
    )
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute(
            "UPDATE write_receipts SET request_json=?, receipt_json=? WHERE write_id=?",
            (changed_request.model_dump_json(), changed_receipt.model_dump_json(), "write.second"),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(value.run.scope)


def test_read_rejects_snapshot_that_no_longer_matches_configuration_history(
    tmp_path: Path,
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle(snap)
    store.write_run_bundle(request(value))
    altered = snap.model_copy(
        update={
            "global_instructions": snap.global_instructions.model_copy(
                update={"text": "Changed configuration history."}
            )
        }
    )
    with sqlite3.connect(tmp_path / "configuration.sqlite") as connection:
        connection.execute(
            "UPDATE snapshots SET payload=? WHERE project_id=? AND snapshot_id=?",
            (altered.model_dump_json(), snap.project.project_id, snap.snapshot_id),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(value.run.scope)


def test_busy_database_reports_bounded_unavailable(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    short = SQLiteExecutionStore(tmp_path / "execution.sqlite", config, timeout=0.05)
    lock = sqlite3.connect(tmp_path / "execution.sqlite", isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            short.write_run_bundle(request(bundle(snap)))
    finally:
        lock.rollback()
        lock.close()


@pytest.mark.parametrize("drift", ["version", "metadata_only", "replacement"])
def test_write_revalidates_format_after_acquiring_transaction_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drift: Literal["version", "metadata_only", "replacement"],
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)

    original_connection = store._connection
    preflight_complete = Event()
    resume_writer = Event()

    @contextmanager
    def paused_connection(*, validate: bool = True) -> Iterator[sqlite3.Connection]:
        with original_connection(validate=validate) as connection:
            if validate:
                preflight_complete.set()
                assert resume_writer.wait(timeout=5)
            yield connection

    monkeypatch.setattr(store, "_connection", paused_connection)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending_write = pool.submit(store.write_run_bundle, request(bundle(snap)))
        assert preflight_complete.wait(timeout=5)
        try:
            with sqlite3.connect(tmp_path / "execution.sqlite", isolation_level=None) as migration:
                migration.execute("BEGIN IMMEDIATE")
                if drift == "replacement":
                    migration.execute("DROP TABLE run_heads")
                    migration.execute("DROP TABLE write_receipts")
                    migration.execute("DROP TABLE metadata")
                    migration.execute("CREATE TABLE unrelated(value TEXT)")
                    migration.execute("PRAGMA application_id=123")
                else:
                    migration.execute("UPDATE metadata SET value='2' WHERE key='format_version'")
                if drift == "version":
                    migration.execute("PRAGMA user_version=2")
                migration.commit()
        finally:
            resume_writer.set()

        with pytest.raises(UnsupportedStorageFormat):
            pending_write.result(timeout=5)

    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        if drift == "replacement":
            assert connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall() == [("unrelated",)]
        else:
            assert connection.execute("SELECT COUNT(*) FROM write_receipts").fetchone()[0] == 0
            assert connection.execute("SELECT COUNT(*) FROM run_heads").fetchone()[0] == 0


def test_independent_writers_race_one_expected_head(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    first_bundle = bundle(snap)
    store.write_run_bundle(request(first_bundle, "write.initial"))
    barrier = Barrier(2)

    def compete(write_id: str) -> str:
        contender = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
        barrier.wait()
        try:
            contender.write_run_bundle(request(first_bundle, write_id, 1))
            return "won"
        except ExecutionStoreConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(compete, ("write.race.a", "write.race.b")))
    assert sorted(results) == ["conflict", "won"]
    race_head = store.get_run_bundle(first_bundle.run.scope)
    assert race_head is not None
    assert race_head.storage_revision == 2


def test_first_construction_and_successful_action_facts_are_consistent(tmp_path: Path) -> None:
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    barrier = Barrier(2)

    def construct() -> SQLiteExecutionStore:
        barrier.wait()
        return SQLiteExecutionStore(tmp_path / "execution.sqlite", config)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = tuple(pool.map(lambda _: construct(), range(2)))
    assert isinstance(first, SQLiteExecutionStore)
    assert isinstance(second, SQLiteExecutionStore)

    snap = snapshot("project.test")
    save_snapshot(config, snap)
    scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.test")
    artifact = ArtifactRecord(
        artifact_id="artifact.action",
        scope=scope,
        locator="artifact:action",
        content_sha256="c" * 64,
        byte_count=3,
        created_at=NOW,
    )
    step = StepRecord(
        step_id="step.test",
        scope=scope,
        description="Run action",
        agent_id="agent.test",
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.test",
        scope=scope,
        step_id=step.step_id,
        agent_id="agent.test",
        provider_id="provider.test",
        profile_id="profile.test",
        attempt_number=1,
        outcome="SUCCEEDED",
        created_at=NOW,
        updated_at=NOW,
        started_at=NOW,
        finished_at=NOW,
    )
    intent = ActionIntent(
        action_id="action.test",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id="agent.test",
        snapshot_id=snap.snapshot_id,
        operation="write",
        target="fixture",
        arguments_json="{}",
    )
    action = ActionRecord(
        intent=intent,
        outcome="SUCCEEDED",
        created_at=NOW,
        updated_at=NOW,
        dispatched_at=NOW,
        finished_at=NOW,
        result_artifact_ids=(artifact.artifact_id,),
    )
    original = bundle(snap, artifacts=(artifact,)).model_copy(
        update={"steps": (step,), "attempts": (attempt,), "actions": (action,)}
    )
    original = ExecutionBundle.model_validate(original.model_dump())
    store = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    store.write_run_bundle(request(original, "write.action"))
    removed = ExecutionBundle.model_validate(
        {**original.model_dump(), "actions": (), "artifacts": ()}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(removed, "write.remove", 1))
    downgraded_action = ActionRecord(
        intent=intent,
        outcome="FAILED",
        created_at=NOW,
        updated_at=NOW,
        dispatched_at=NOW,
        finished_at=NOW,
    )
    downgraded = ExecutionBundle.model_validate(
        {**original.model_dump(), "actions": (downgraded_action,)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(downgraded, "write.downgrade", 1))
    edited_artifact = artifact.model_copy(update={"locator": "artifact:edited"})
    edited = ExecutionBundle.model_validate(
        {**original.model_dump(), "artifacts": (edited_artifact,)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(edited, "write.edit-artifact", 1))
    head = store.get_run_bundle(scope)
    assert head is not None
    assert head.storage_revision == 1
    assert head.bundle.actions == (action,)
    assert head.bundle.artifacts == (artifact,)


def test_later_action_outcome_cannot_erase_known_dispatch_fact(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.test")
    step = StepRecord(
        step_id="step.dispatch",
        scope=scope,
        description="Run action",
        agent_id="agent.test",
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.dispatch",
        scope=scope,
        step_id=step.step_id,
        agent_id="agent.test",
        provider_id="provider.test",
        profile_id="profile.test",
        attempt_number=1,
        outcome="RUNNING",
        created_at=NOW,
        updated_at=NOW,
        started_at=NOW,
    )
    intent = ActionIntent(
        action_id="action.dispatch",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id="agent.test",
        snapshot_id=snap.snapshot_id,
        operation="write",
        target="fixture",
        arguments_json="{}",
    )
    dispatched = ActionRecord(
        intent=intent,
        outcome="DISPATCHED",
        created_at=NOW,
        updated_at=NOW,
        dispatched_at=NOW,
    )
    first = ExecutionBundle.model_validate(
        bundle(snap).model_dump()
        | {"steps": (step,), "attempts": (attempt,), "actions": (dispatched,)}
    )
    store.write_run_bundle(request(first, "write.dispatched"))
    erased = ActionRecord(intent=intent, created_at=NOW, updated_at=NOW)
    second = ExecutionBundle.model_validate(first.model_dump() | {"actions": (erased,)})
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(second, "write.erase-dispatch", 1))


@pytest.mark.parametrize("terminal_outcome", ("FAILED", "CANCELLED"))
def test_terminal_action_outcome_cannot_be_rewritten_on_write(
    tmp_path: Path, terminal_outcome: Literal["FAILED", "CANCELLED"]
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    original = bundle_with_action(snap, terminal_outcome)
    store.write_run_bundle(request(original, "write.terminal"))
    changed = bundle_with_action(snap, "SUCCEEDED")
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.rewrite-terminal", 1))
    head = store.get_run_bundle(original.run.scope)
    assert head is not None
    assert head.bundle == original


def test_read_rejects_history_tampering_that_rewrites_terminal_action(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    original = bundle_with_action(snap, "FAILED")
    store.write_run_bundle(request(original, "write.failed"))
    changed = bundle_with_action(snap, "SUCCEEDED")
    changed_request = request(changed, "write.tampered", 1)
    changed_receipt = ExecutionWriteReceipt(
        write_id=changed_request.write_id,
        stored=StoredExecutionBundle(storage_revision=2, bundle=changed),
        committed_at=NOW,
    )
    with sqlite3.connect(tmp_path / "execution.sqlite") as connection:
        connection.execute(
            "INSERT INTO write_receipts(project_id, task_id, run_id, write_id, "
            "storage_revision, request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                original.run.scope.project_id,
                original.run.scope.task_id,
                original.run.scope.run_id,
                changed_request.write_id,
                2,
                changed_request.model_dump_json(),
                changed_receipt.model_dump_json(),
            ),
        )
        connection.execute(
            "UPDATE run_heads SET storage_revision=?, write_id=? "
            "WHERE project_id=? AND task_id=? AND run_id=?",
            (
                2,
                changed_request.write_id,
                original.run.scope.project_id,
                original.run.scope.task_id,
                original.run.scope.run_id,
            ),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(original.run.scope)


def test_unknown_action_can_resolve_to_success_without_erasing_known_facts(
    tmp_path: Path,
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    unresolved = bundle_with_action(snap, "UNKNOWN")
    store.write_run_bundle(request(unresolved, "write.unknown"))
    resolved = bundle_with_action(snap, "SUCCEEDED")
    receipt = store.write_run_bundle(request(resolved, "write.resolved", 1))
    assert receipt.stored.storage_revision == 2
    assert receipt.stored.bundle.actions[0].outcome == "SUCCEEDED"


def _tamper_with_revision_two(
    path: Path, original: ExecutionBundle, changed: ExecutionBundle
) -> None:
    changed_request = request(changed, "write.tampered-history", 1)
    changed_receipt = ExecutionWriteReceipt(
        write_id=changed_request.write_id,
        stored=StoredExecutionBundle(storage_revision=2, bundle=changed),
        committed_at=NOW,
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO write_receipts(project_id, task_id, run_id, write_id, "
            "storage_revision, request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                original.run.scope.project_id,
                original.run.scope.task_id,
                original.run.scope.run_id,
                changed_request.write_id,
                2,
                changed_request.model_dump_json(),
                changed_receipt.model_dump_json(),
            ),
        )
        connection.execute(
            "UPDATE run_heads SET storage_revision=2, write_id=? "
            "WHERE project_id=? AND task_id=? AND run_id=?",
            (
                changed_request.write_id,
                original.run.scope.project_id,
                original.run.scope.task_id,
                original.run.scope.run_id,
            ),
        )


@pytest.mark.parametrize(
    "mutation",
    (
        "remove",
        "reorder",
        "step_reorder",
        "step_identity",
        "attempt_identity",
        "terminal",
        "terminal_step",
    ),
)
def test_step_and_attempt_history_is_preserved_on_write_and_read(
    tmp_path: Path, mutation: str
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    outcomes: tuple[Literal["SUCCEEDED", "FAILED"], ...] = (
        ("SUCCEEDED", "FAILED") if mutation == "reorder" else ("SUCCEEDED",)
    )
    original = bundle_with_attempt_history(snap, outcomes=outcomes)
    if mutation == "step_reorder":
        second_step = StepRecord(
            step_id="step.history.2",
            scope=original.run.scope,
            description="Second step",
            agent_id="agent.test",
            created_at=NOW,
            updated_at=NOW,
        )
        original = ExecutionBundle.model_validate(
            original.model_dump() | {"steps": (*original.steps, second_step)}
        )
    elif mutation == "terminal_step":
        terminal_step = original.steps[0].model_copy(update={"state": "FAILED", "finished_at": NOW})
        terminal_attempt = original.attempts[0].model_copy(
            update={"outcome": "FAILED", "started_at": NOW, "finished_at": NOW}
        )
        original = ExecutionBundle.model_validate(
            original.model_dump() | {"steps": (terminal_step,), "attempts": (terminal_attempt,)}
        )
    store.write_run_bundle(request(original, "write.history"))

    data = original.model_dump()
    if mutation == "remove":
        data["steps"] = ()
        data["attempts"] = ()
    elif mutation == "reorder":
        data["attempts"] = tuple(reversed(original.attempts))
    elif mutation == "step_reorder":
        data["steps"] = tuple(reversed(original.steps))
    elif mutation == "step_identity":
        data["steps"] = (original.steps[0].model_copy(update={"description": "Edited"}),)
    elif mutation == "attempt_identity":
        data["attempts"] = (original.attempts[0].model_copy(update={"attempt_number": 2}),)
    elif mutation == "terminal_step":
        data["steps"] = (original.steps[0].model_copy(update={"state": "CANCELLED"}),)
    else:
        data["attempts"] = (original.attempts[0].model_copy(update={"outcome": "FAILED"}),)
    changed = ExecutionBundle.model_validate(data)

    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.invalid-history", 1))
    _tamper_with_revision_two(tmp_path / "execution.sqlite", original, changed)
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(original.run.scope)


def test_step_and_attempt_lifecycle_updates_preserve_recorded_facts(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    pending = bundle_with_attempt_history(snap)
    store.write_run_bundle(request(pending, "write.pending"))

    running_attempt = pending.attempts[0].model_copy(
        update={"outcome": "RUNNING", "started_at": NOW}
    )
    running_step = pending.steps[0].model_copy(update={"state": "RUNNING"})
    running = ExecutionBundle.model_validate(
        pending.model_dump() | {"steps": (running_step,), "attempts": (running_attempt,)}
    )
    store.write_run_bundle(request(running, "write.running", 1))

    unknown_attempt = running_attempt.model_copy(update={"outcome": "UNKNOWN"})
    unknown = ExecutionBundle.model_validate(
        running.model_dump() | {"attempts": (unknown_attempt,)}
    )
    erased_start = unknown_attempt.model_copy(update={"started_at": None})
    invalid_unknown = ExecutionBundle.model_validate(
        running.model_dump() | {"attempts": (erased_start,)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(invalid_unknown, "write.erased-start", 2))
    store.write_run_bundle(request(unknown, "write.unknown-attempt", 2))

    reconciliation = AttemptReconciliation(
        actor_kind="USER",
        actor_id="actor.test",
        decided_at=NOW,
        reason="Operator confirmed the attempt outcome.",
        workspace_commit_id="a" * 40,
    )
    reconciled_attempt = unknown_attempt.model_copy(
        update={"outcome": "FAILED", "finished_at": NOW, "reconciliation": reconciliation}
    )
    failed_step = running_step.model_copy(update={"state": "FAILED", "finished_at": NOW})
    reconciled = ExecutionBundle.model_validate(
        unknown.model_dump() | {"steps": (failed_step,), "attempts": (reconciled_attempt,)}
    )
    receipt = store.write_run_bundle(request(reconciled, "write.reconciled", 3))
    assert receipt.stored.bundle.attempts[0].reconciliation == reconciliation


def test_appended_attempts_are_single_and_consecutive_per_step(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    with_attempt = bundle_with_attempt_history(snap)
    first_attempt = with_attempt.attempts[0].model_copy(
        update={"outcome": "FAILED", "started_at": NOW, "finished_at": NOW}
    )
    running_step = with_attempt.steps[0].model_copy(update={"state": "RUNNING"})
    initial = ExecutionBundle.model_validate(
        with_attempt.model_dump() | {"steps": (running_step,), "attempts": ()}
    )
    store.write_run_bundle(request(initial, "write.initial"))

    first_revision = ExecutionBundle.model_validate(
        initial.model_dump() | {"attempts": (first_attempt,)}
    )
    store.write_run_bundle(request(first_revision, "write.first-attempt", 1))
    second_attempt = first_attempt.model_copy(
        update={"attempt_id": "attempt.history.2", "attempt_number": 2}
    )
    third_attempt = second_attempt.model_copy(
        update={"attempt_id": "attempt.history.3", "attempt_number": 3}
    )
    multiple_new = ExecutionBundle.model_validate(
        first_revision.model_dump() | {"attempts": (first_attempt, second_attempt, third_attempt)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(multiple_new, "write.multiple-attempts", 2))

    second_revision = ExecutionBundle.model_validate(
        first_revision.model_dump() | {"attempts": (first_attempt, second_attempt)}
    )
    store.write_run_bundle(request(second_revision, "write.second-attempt", 2))

    skipped_number = third_attempt.model_copy(update={"attempt_number": 4})
    nonconsecutive = ExecutionBundle.model_validate(
        second_revision.model_dump() | {"attempts": (first_attempt, second_attempt, skipped_number)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(nonconsecutive, "write.skipped-attempt", 3))


def test_appended_attempt_requires_previous_attempts_to_be_settled(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    first = bundle_with_attempt_history(snap)
    store.write_run_bundle(request(first, "write.unresolved-initial"))

    second_attempt = first.attempts[0].model_copy(
        update={"attempt_id": "attempt.history.2", "attempt_number": 2}
    )
    appended = ExecutionBundle.model_validate(
        first.model_dump() | {"attempts": (*first.attempts, second_attempt)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(appended, "write.after-unresolved", 1))


def test_multiple_steps_cannot_be_appended_in_one_revision(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    initial = bundle_with_attempt_history(snap)
    store.write_run_bundle(request(initial, "write.initial-step"))
    second = initial.steps[0].model_copy(update={"step_id": "step.history.2"})
    third = initial.steps[0].model_copy(update={"step_id": "step.history.3"})
    changed = ExecutionBundle.model_validate(
        initial.model_dump() | {"steps": (*initial.steps, second, third)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.multiple-steps", 1))


@pytest.mark.parametrize(
    ("attempt_outcome", "step_state"),
    (("FAILED", "FAILED"), ("SUCCEEDED", "COMPLETED")),
)
def test_one_step_can_be_appended_when_prior_step_and_attempt_settle(
    tmp_path: Path,
    attempt_outcome: Literal["FAILED", "SUCCEEDED"],
    step_state: Literal["FAILED", "COMPLETED"],
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    initial = bundle_with_attempt_history(snap, outcomes=("RUNNING",))
    running_step = initial.steps[0].model_copy(update={"state": "RUNNING"})
    initial = ExecutionBundle.model_validate(initial.model_dump() | {"steps": (running_step,)})
    store.write_run_bundle(request(initial, "write.running-step"))

    terminal_step = running_step.model_copy(update={"state": step_state, "finished_at": NOW})
    terminal_attempt = initial.attempts[0].model_copy(
        update={"outcome": attempt_outcome, "finished_at": NOW}
    )
    next_step = running_step.model_copy(
        update={
            "step_id": "step.history.2",
            "description": "Continue with the next step",
            "state": "PENDING",
        }
    )
    changed = ExecutionBundle.model_validate(
        initial.model_dump()
        | {"steps": (terminal_step, next_step), "attempts": (terminal_attempt,)}
    )
    receipt = store.write_run_bundle(request(changed, "write.next-step", 1))
    assert tuple(step.step_id for step in receipt.stored.bundle.steps) == (
        "step.history",
        "step.history.2",
    )


def test_completed_step_cannot_be_rewritten(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle_with_attempt_history(snap, outcomes=("SUCCEEDED",))
    completed_step = value.steps[0].model_copy(update={"state": "COMPLETED", "finished_at": NOW})
    original = ExecutionBundle.model_validate(value.model_dump() | {"steps": (completed_step,)})
    store.write_run_bundle(request(original, "write.completed-step"))

    changed_step = completed_step.model_copy(update={"state": "FAILED"})
    changed = ExecutionBundle.model_validate(original.model_dump() | {"steps": (changed_step,)})
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.rewrite-completed-step", 1))
    _tamper_with_revision_two(tmp_path / "execution.sqlite", original, changed)
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(original.run.scope)


def test_terminal_attempt_cannot_gain_a_start_fact(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle_with_attempt_history(snap, outcomes=("FAILED",))
    attempt_without_start = value.attempts[0].model_copy(update={"started_at": None})
    original = ExecutionBundle.model_validate(
        value.model_dump() | {"attempts": (attempt_without_start,)}
    )
    store.write_run_bundle(request(original, "write.failed-without-start"))

    changed_attempt = attempt_without_start.model_copy(update={"started_at": NOW})
    changed = ExecutionBundle.model_validate(
        original.model_dump() | {"attempts": (changed_attempt,)}
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.add-terminal-start", 1))
    _tamper_with_revision_two(tmp_path / "execution.sqlite", original, changed)
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(original.run.scope)


def test_terminal_step_cannot_advance_update_time(tmp_path: Path) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle_with_attempt_history(snap, outcomes=("FAILED",))
    terminal_step = value.steps[0].model_copy(update={"state": "FAILED", "finished_at": NOW})
    original = ExecutionBundle.model_validate(value.model_dump() | {"steps": (terminal_step,)})
    store.write_run_bundle(request(original, "write.terminal-step"))

    changed_step = terminal_step.model_copy(update={"updated_at": NOW + timedelta(minutes=1)})
    changed = ExecutionBundle.model_validate(
        original.model_dump()
        | {
            "task": original.task.model_copy(update={"updated_at": changed_step.updated_at}),
            "run": original.run.model_copy(update={"updated_at": changed_step.updated_at}),
            "steps": (changed_step,),
        }
    )
    with pytest.raises(ExecutionStoreConflict):
        store.write_run_bundle(request(changed, "write.advance-terminal-step", 1))
    _tamper_with_revision_two(tmp_path / "execution.sqlite", original, changed)
    with pytest.raises(StorageCorruptionError):
        store.get_run_bundle(original.run.scope)


def test_product_cancellation_can_rewrite_only_the_final_terminal_step(
    tmp_path: Path,
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle_with_attempt_history(snap, outcomes=("FAILED",))
    terminal_step = value.steps[0].model_copy(update={"state": "FAILED", "finished_at": NOW})
    original = ExecutionBundle.model_validate(
        value.model_dump()
        | {
            "task": value.task.model_copy(update={"runner_kind": "PRODUCT"}),
            "steps": (terminal_step,),
        }
    )
    store.write_run_bundle(request(original, "write.product-failed-step"))

    stamp = NOW + timedelta(minutes=1)
    cancelled_step = terminal_step.model_copy(
        update={"state": "CANCELLED", "end_reason": None, "finished_at": stamp, "updated_at": stamp}
    )
    changed = ExecutionBundle.model_validate(
        original.model_dump()
        | {
            "task": original.task.model_copy(update={"updated_at": stamp}),
            "run": original.run.model_copy(update={"updated_at": stamp}),
            "steps": (cancelled_step,),
        }
    )
    receipt = store.write_run_bundle(request(changed, "write.product-cancel", 1))
    assert receipt.stored.bundle.steps[0].state == "CANCELLED"


@pytest.mark.parametrize(("exit_mode", "expected_present"), (("before", False), ("after", True)))
def test_child_exit_around_actual_commit_never_leaves_half_write(
    tmp_path: Path, exit_mode: str, expected_present: bool
) -> None:
    config, store = stores(tmp_path)
    snap = snapshot("project.test")
    save_snapshot(config, snap)
    value = bundle(snap)
    write_request = request(value)
    child = r"""
import os, sqlite3, sys
from pathlib import Path
from agent_harness.state import (
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    ExecutionWriteRequest,
)
original_connect = sqlite3.connect
mode = sys.argv[3]
class ExitConnection(sqlite3.Connection):
    def commit(self):
        if mode == "before":
            os._exit(71)
        super().commit()
        os._exit(72)
def connect(*args, **kwargs):
    kwargs["factory"] = ExitConnection
    return original_connect(*args, **kwargs)
sqlite3.connect = connect
configuration = SQLiteConfigurationStore(Path(sys.argv[1]))
execution = SQLiteExecutionStore(Path(sys.argv[2]), configuration)
execution.write_run_bundle(ExecutionWriteRequest.model_validate_json(sys.argv[4]))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            child,
            str(tmp_path / "configuration.sqlite"),
            str(tmp_path / "execution.sqlite"),
            exit_mode,
            write_request.model_dump_json(),
        ],
        timeout=15,
        check=False,
    )
    assert result.returncode == (72 if expected_present else 71)
    found = SQLiteExecutionStore(tmp_path / "execution.sqlite", config).get_run_bundle(
        value.run.scope
    )
    assert (found is not None) is expected_present
    if found is not None:
        assert found.storage_revision == 1
        assert found.bundle == value
