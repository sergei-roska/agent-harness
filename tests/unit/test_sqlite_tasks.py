import hashlib
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any, cast

import pytest
from pydantic import ValidationError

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
    ExecutionStore,
    ExecutionWriteRequest,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteTaskStore,
    StorageCorruptionError,
    StorageUnavailable,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskReferenceError,
    TaskStoreConflict,
    TaskWriteReceipt,
    TaskWriteRequest,
    UnsupportedStorageFormat,
    artifact_locator,
    validate_task_write_receipt,
)

NOW = datetime(2026, 11, 3, 10, tzinfo=UTC)
POLICY_PIN = "a" * 64


def snapshot() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id="project.task",
        config_revision=1,
        name="Task project",
        workspace_ref="workspace:task",
        project_type="test",
        enabled_role_ids=("role.task",),
        enabled_agent_ids=("agent.task",),
    )
    role = RoleDefinition(role_id="role.task", revision=1, name="Task role")
    profile = AccountProfile(
        profile_id="profile.task", revision=1, name="Task profile", provider_id="provider.task"
    )
    agent = AgentDefinition(
        agent_id="agent.task",
        revision=1,
        name="Task agent",
        role_id="role.task",
        role_revision=1,
        provider_id="provider.task",
        profile_id="profile.task",
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.task",
        created_at=NOW - timedelta(minutes=5),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.task", revision=1, text="Fixture only."
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_task(
    config: ConfigurationSnapshot,
    *,
    task_id: str = "task.one",
    state: str = "PENDING",
    updated_at: datetime = NOW,
    finished_at: datetime | None = None,
    result_refs: tuple[ArtifactReference, ...] = (),
    validation_refs: tuple[ArtifactReference, ...] = (),
    goal: str = "Complete a fixture task.",
    snapshot_id: str | None = None,
) -> TaskRecord:
    return TaskRecord(
        project_id=config.project.project_id,
        task_id=task_id,
        snapshot_id=snapshot_id or config.snapshot_id,
        goal=goal,
        constraints=("No external effects.",),
        acceptance_criteria=("Retain the fixture result.",),
        state=state,  # type: ignore[arg-type]
        created_at=NOW - timedelta(minutes=3),
        updated_at=updated_at,
        finished_at=finished_at,
        result_artifact_refs=result_refs,
        validation_artifact_refs=validation_refs,
    )


def make_reference(
    artifact_id: str = "artifact.one", *, task_id: str = "task.one", run_id: str = "run.main"
) -> ArtifactReference:
    return ArtifactReference(
        artifact_id=artifact_id,
        scope=RunScope(project_id="project.task", task_id=task_id, run_id=run_id),
    )


def make_artifact(
    reference: ArtifactReference,
    *,
    content: bytes = b"retained task evidence",
    created_at: datetime = NOW - timedelta(minutes=2, seconds=30),
) -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=reference.artifact_id,
        scope=reference.scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="application/octet-stream",
        created_at=created_at,
    )


def make_bundle(
    config: ConfigurationSnapshot,
    scope: RunScope,
    *,
    goal: str = "Complete a fixture task.",
    artifacts: tuple[ArtifactRecord, ...] = (),
) -> ExecutionBundle:
    run_created = NOW - timedelta(minutes=2, seconds=30)
    task = TaskRecord(
        project_id=scope.project_id,
        task_id=scope.task_id,
        snapshot_id=config.snapshot_id,
        goal=goal,
        constraints=("No external effects.",),
        acceptance_criteria=("Retain the fixture result.",),
        state="PENDING",
        created_at=NOW - timedelta(minutes=3),
        updated_at=run_created,
    )
    return ExecutionBundle(
        snapshot=config,
        task=task,
        run=RunRecord(
            scope=scope,
            snapshot_id=config.snapshot_id,
            state="PENDING",
            created_at=run_created,
            updated_at=run_created,
        ),
        artifacts=artifacts,
    )


def setup_stores(
    tmp_path: Path,
) -> tuple[
    ConfigurationSnapshot,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteTaskStore,
]:
    config = snapshot()
    configuration_store = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    configuration_store.save_project_revision(config.project, None)
    configuration_store.save_snapshot(config)
    execution_store = SQLiteExecutionStore(tmp_path / "execution.sqlite", configuration_store)
    task_store = SQLiteTaskStore(tmp_path / "tasks.sqlite", configuration_store, execution_store)
    return config, configuration_store, execution_store, task_store


def request(
    task: TaskRecord,
    write_id: str,
    expected_revision: int | None,
    *,
    current_run: RunScope | None = None,
    evaluation_plan_sha256: str | None = None,
    reason: str = "fixture transition",
) -> TaskWriteRequest:
    return TaskWriteRequest(
        write_id=write_id,
        task=task,
        current_run=current_run,
        evaluation_plan_sha256=evaluation_plan_sha256,
        reason=reason,
        expected_revision=expected_revision,
    )


def task_update(task: TaskRecord, **updates: object) -> TaskRecord:
    values = task.model_dump(mode="python")
    values.update(updates)
    return TaskRecord.model_validate(values)


def prepare_run(
    execution: SQLiteExecutionStore,
    config: ConfigurationSnapshot,
    scope: RunScope,
    *,
    goal: str = "Complete a fixture task.",
    artifacts: tuple[ArtifactRecord, ...] = (),
    write_id: str = "write.run",
) -> None:
    execution.write_run_bundle(
        ExecutionWriteRequest(
            write_id=write_id,
            bundle=make_bundle(config, scope, goal=goal, artifacts=artifacts),
        )
    )


def test_task_models_roundtrip_strict_fields_and_receipt_validation() -> None:
    config = snapshot()
    task = make_task(config)
    key = TaskKey(project_id=task.project_id, task_id=task.task_id)
    initial = request(task, "write.initial", None, evaluation_plan_sha256=POLICY_PIN)
    receipt = TaskWriteReceipt(
        write_id=initial.write_id,
        stored=StoredTaskRecord(
            storage_revision=1,
            task=task,
            current_run=None,
            evaluation_plan_sha256=POLICY_PIN,
        ),
        reason=initial.reason,
        committed_at=NOW,
    )
    validate_task_write_receipt(initial, receipt)
    assert TaskKey.model_validate_json(key.model_dump_json()) == key
    assert TaskWriteRequest.model_validate_json(initial.model_dump_json()) == initial
    assert TaskWriteReceipt.model_validate_json(receipt.model_dump_json()) == receipt
    assert TaskWriteRequest.model_json_schema()["properties"]["expected_revision"]
    with pytest.raises(ValueError):
        validate_task_write_receipt(initial, receipt.model_copy(update={"reason": "changed"}))
    with pytest.raises(ValidationError):
        TaskWriteRequest.model_validate({**initial.model_dump(), "expected_revision": True})
    with pytest.raises(ValidationError):
        TaskWriteRequest.model_validate({**initial.model_dump(), "unknown": "field"})
    with pytest.raises(ValidationError):
        TaskWriteRequest.model_validate({**initial.model_dump(), "reason": " "})
    with pytest.raises(ValidationError):
        TaskWriteRequest.model_validate({**initial.model_dump(), "reason": "x" * 1025})


def test_initial_creation_config_binding_and_immutable_task_pin(tmp_path: Path) -> None:
    config, _, _, store = setup_stores(tmp_path)
    task = make_task(config)
    first = request(task, "write.initial", None, evaluation_plan_sha256=POLICY_PIN)
    receipt = store.write_task(first)
    assert receipt.stored.storage_revision == 1
    assert (
        store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id)) == receipt.stored
    )
    assert store.get_task_revision(receipt.stored.key, 1) == receipt
    assert store.get_task_revision(receipt.stored.key, 2) is None

    with pytest.raises(TaskStoreConflict):
        store.write_task(request(task, "write.empty", 1, evaluation_plan_sha256=POLICY_PIN))
    changed_goal = task_update(task, goal="Changed immutable goal.")
    with pytest.raises(TaskStoreConflict):
        store.write_task(request(changed_goal, "write.goal", 1, evaluation_plan_sha256=POLICY_PIN))
    with pytest.raises(TaskStoreConflict):
        store.write_task(request(task, "write.pin", 1, evaluation_plan_sha256=None))
    missing_snapshot = task_update(task, snapshot_id="snapshot.missing", task_id="task.missing")
    with pytest.raises(TaskReferenceError):
        store.write_task(request(missing_snapshot, "write.snapshot", None))
    assert store.get_task_revision(receipt.stored.key, 1) == receipt


@pytest.mark.parametrize("terminal_state", ("FAILED", "CANCELLED"))
def test_prestart_terminal_failure_and_cancellation_are_immutable(
    tmp_path: Path, terminal_state: str
) -> None:
    config, _, _, store = setup_stores(tmp_path)
    pending = make_task(config)
    initial = store.write_task(request(pending, "write.pending", None))
    finished = NOW + timedelta(minutes=1)
    terminal = task_update(
        pending,
        state=terminal_state,
        updated_at=finished,
        finished_at=finished,
    )
    terminal_receipt = store.write_task(request(terminal, "write.terminal", 1))
    assert terminal_receipt.stored.current_run is None
    assert store.get_task(initial.stored.key) == terminal_receipt.stored
    with pytest.raises(TaskStoreConflict):
        store.write_task(request(terminal, "write.after-terminal", 2))
    assert store.write_task(request(pending, "write.pending", None)) == initial


def test_attachment_allowed_transition_chain_and_historical_run_projection(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    prepare_run(execution, config, scope)
    first = store.write_task(request(task, "write.pending", None))
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    attached = store.write_task(request(running, "write.running", 1, current_run=scope))
    waiting = task_update(running, state="WAITING_FOR_QUOTA", updated_at=NOW + timedelta(seconds=2))
    second = store.write_task(request(waiting, "write.waiting", 2, current_run=scope))
    recovering = task_update(waiting, state="RECOVERING", updated_at=NOW + timedelta(seconds=3))
    third = store.write_task(request(recovering, "write.recovering", 3, current_run=scope))
    waiting_approval = task_update(
        recovering, state="WAITING_FOR_APPROVAL", updated_at=NOW + timedelta(seconds=4)
    )
    fourth = store.write_task(request(waiting_approval, "write.approval", 4, current_run=scope))
    running_again = task_update(
        waiting_approval, state="RUNNING", updated_at=NOW + timedelta(seconds=5)
    )
    fifth = store.write_task(request(running_again, "write.running-again", 5, current_run=scope))
    assert first.stored.task.state == "PENDING"
    assert second.stored.task.state == "WAITING_FOR_QUOTA"
    assert third.stored.task.state == "RECOVERING"
    assert fourth.stored.task.state == "WAITING_FOR_APPROVAL"
    assert fifth.stored.task.state == "RUNNING"
    assert attached.stored.current_run == scope
    run_head = execution.get_run_bundle(scope)
    assert run_head is not None and run_head.bundle.run.state == "PENDING"
    assert store.get_task_revision(fifth.stored.key, 2) == attached

    for terminal_state in ("FAILED", "CANCELLED", "COMPLETED"):
        updates: dict[str, object] = {
            "state": terminal_state,
            "updated_at": NOW + timedelta(seconds=6),
        }
        if terminal_state != "COMPLETED":
            updates["finished_at"] = NOW + timedelta(seconds=6)
        else:
            updates["finished_at"] = NOW + timedelta(seconds=6)
        if terminal_state == "COMPLETED":
            updates["validation_artifact_refs"] = (make_reference(),)
        with pytest.raises(TaskStoreConflict):
            store.write_task(
                request(
                    task_update(running_again, **updates),
                    f"write.terminal.{terminal_state.lower()}",
                    6,
                    current_run=scope,
                )
            )
    assert store.get_task(fifth.stored.key) == fifth.stored


@pytest.mark.parametrize(
    ("source_state", "target_state"),
    (
        ("RUNNING", "WAITING_FOR_QUOTA"),
        ("RUNNING", "WAITING_FOR_APPROVAL"),
        ("RUNNING", "RECOVERING"),
        ("WAITING_FOR_QUOTA", "RUNNING"),
        ("WAITING_FOR_QUOTA", "RECOVERING"),
        ("WAITING_FOR_APPROVAL", "RUNNING"),
        ("WAITING_FOR_APPROVAL", "RECOVERING"),
        ("RECOVERING", "RUNNING"),
        ("RECOVERING", "WAITING_FOR_QUOTA"),
        ("RECOVERING", "WAITING_FOR_APPROVAL"),
    ),
)
def test_each_supported_started_transition_is_writable(
    tmp_path: Path, source_state: str, target_state: str
) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.edge")
    prepare_run(execution, config, scope)
    store.write_task(request(task, "write.pending", None))
    revision = 1
    current = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    store.write_task(request(current, "write.running", revision, current_run=scope))
    revision += 1
    source_path: dict[str, tuple[str, ...]] = {
        "RUNNING": (),
        "WAITING_FOR_QUOTA": ("WAITING_FOR_QUOTA",),
        "WAITING_FOR_APPROVAL": ("WAITING_FOR_APPROVAL",),
        "RECOVERING": ("RECOVERING",),
    }
    for index, next_state in enumerate((*source_path[source_state], target_state), start=2):
        current = task_update(
            current,
            state=next_state,
            updated_at=NOW + timedelta(seconds=index),
        )
        store.write_task(request(current, f"write.edge.{index}", revision, current_run=scope))
        revision += 1
    stored = store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id))
    assert stored is not None and stored.task.state == target_state


def test_same_state_append_empty_revision_rejection_and_cross_category_reference(
    tmp_path: Path,
) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    reference = make_reference()
    artifact = make_artifact(reference)
    prepare_run(execution, config, scope, artifacts=(artifact,))
    store.write_task(request(task, "write.pending", None))
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    store.write_task(request(running, "write.running", 1, current_run=scope))

    with pytest.raises(TaskStoreConflict):
        store.write_task(request(running, "write.empty-same-state", 2, current_run=scope))
    result = task_update(
        running,
        updated_at=NOW + timedelta(seconds=2),
        result_artifact_refs=(reference,),
    )
    result_receipt = store.write_task(request(result, "write.result", 2, current_run=scope))
    validation = task_update(
        result,
        updated_at=NOW + timedelta(seconds=3),
        validation_artifact_refs=(reference,),
    )
    validation_receipt = store.write_task(
        request(validation, "write.validation", 3, current_run=scope)
    )
    assert result_receipt.stored.task.result_artifact_refs == (reference,)
    assert validation_receipt.stored.task.validation_artifact_refs == (reference,)
    assert validation_receipt.stored.task.result_artifact_refs == (reference,)
    assert store.get_task(validation_receipt.stored.key) == validation_receipt.stored


@pytest.mark.parametrize(
    "changes",
    (
        {},
        {"updated_at": NOW + timedelta(seconds=1)},
    ),
)
def test_pending_same_state_writes_without_artifact_append_are_rejected(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    config, _, _, store = setup_stores(tmp_path)
    pending = make_task(config)
    initial = store.write_task(request(pending, "write.pending", None))
    with pytest.raises(TaskStoreConflict):
        store.write_task(
            request(task_update(pending, **changes), "write.pending-noop", 1, reason="changed")
        )
    assert store.get_task(TaskKey(project_id=pending.project_id, task_id=pending.task_id)) == (
        initial.stored
    )


def test_initial_terminal_shapes_and_cross_project_task_keys_are_rejected(
    tmp_path: Path,
) -> None:
    config, _, _, store = setup_stores(tmp_path)
    pending = make_task(config)
    for state in ("FAILED", "CANCELLED", "COMPLETED"):
        finished = NOW + timedelta(minutes=1)
        updates: dict[str, object] = {
            "state": state,
            "updated_at": finished,
            "finished_at": finished,
        }
        if state == "COMPLETED":
            updates["validation_artifact_refs"] = (make_reference(),)
        terminal = task_update(pending, **updates)
        if state == "COMPLETED":
            with pytest.raises(TaskStoreConflict):
                store.write_task(request(terminal, f"write.initial.{state.lower()}", None))
        else:
            with pytest.raises(TaskStoreConflict):
                store.write_task(request(terminal, f"write.initial.{state.lower()}", None))

    cross_project = task_update(pending, project_id="project.other")
    with pytest.raises(TaskReferenceError):
        store.write_task(request(cross_project, "write.cross-project", None))
    assert store.get_task(TaskKey(project_id=pending.project_id, task_id=pending.task_id)) is None


def test_run_scope_and_run_history_must_match_selected_task_scope(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    store.write_task(request(task, "write.pending", None))
    other_scope = RunScope(project_id=task.project_id, task_id="task.other", run_id="run.other")
    prepare_run(execution, config, other_scope)
    other_project_scope = RunScope(
        project_id="project.other", task_id=task.task_id, run_id="run.other-project"
    )
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    with pytest.raises(TaskStoreConflict):
        store.write_task(request(running, "write.wrong-scope", 1, current_run=other_scope))
    with pytest.raises(TaskStoreConflict):
        store.write_task(
            request(running, "write.wrong-project", 1, current_run=other_project_scope)
        )

    selected = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.selected")
    returned_scope = RunScope(
        project_id=task.project_id, task_id=task.task_id, run_id="run.returned"
    )
    prepare_run(execution, config, selected)
    prepare_run(execution, config, returned_scope, write_id="write.returned")

    class WrongScopeHistory:
        def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
            return execution.get_run_bundle(returned_scope if scope == selected else scope)

        def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
            return execution.get_artifact(reference)

    wrong_history_store = SQLiteTaskStore(
        tmp_path / "wrong-history.sqlite",
        store._configuration_store,
        cast(ExecutionStore, WrongScopeHistory()),
    )
    wrong_history_initial = wrong_history_store.write_task(request(task, "write.pending", None))
    with pytest.raises(TaskReferenceError):
        wrong_history_store.write_task(
            request(running, "write.wrong-history", 1, current_run=selected)
        )
    assert (
        wrong_history_store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id))
        == wrong_history_initial.stored
    )


def test_exact_replay_after_later_revisions_and_changed_replay_conflict(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    prepare_run(execution, config, scope)
    initial_request = request(task, "write.pending", None)
    initial = store.write_task(initial_request)
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    store.write_task(request(running, "write.running", 1, current_run=scope))
    waiting = task_update(running, state="WAITING_FOR_QUOTA", updated_at=NOW + timedelta(seconds=2))
    latest = store.write_task(request(waiting, "write.waiting", 2, current_run=scope))

    assert store.write_task(initial_request) == initial
    assert (
        store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id)) == latest.stored
    )
    with pytest.raises(TaskStoreConflict):
        store.write_task(request(task, "write.pending", None, reason="different request"))


def test_invalid_and_missing_artifact_references_do_not_mutate_task(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    prepare_run(execution, config, scope)
    store.write_task(request(task, "write.pending", None))
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    store.write_task(request(running, "write.running", 1, current_run=scope))

    missing = make_reference("artifact.missing")
    with pytest.raises(TaskReferenceError):
        store.write_task(
            request(
                task_update(
                    running,
                    updated_at=NOW + timedelta(seconds=2),
                    result_artifact_refs=(missing,),
                ),
                "write.missing-reference",
                2,
                current_run=scope,
            )
        )
    foreign = make_reference("artifact.foreign", task_id="task.foreign")
    with pytest.raises(TaskReferenceError):
        store.write_task(
            request(
                task_update(
                    running,
                    updated_at=NOW + timedelta(seconds=2),
                    result_artifact_refs=(foreign,),
                ),
                "write.foreign-reference",
                2,
                current_run=scope,
            )
        )
    assert store.get_task(running_key := TaskKey(project_id=task.project_id, task_id=task.task_id))
    running_receipt = store.get_task_revision(running_key, 2)
    assert running_receipt is not None and running_receipt.stored.task == running


def test_full_scope_chain_and_head_corruption_fail_closed(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    prepare_run(execution, config, scope)
    store.write_task(request(task, "write.pending", None))
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    store.write_task(request(running, "write.running", 1, current_run=scope))
    waiting = task_update(running, state="WAITING_FOR_QUOTA", updated_at=NOW + timedelta(seconds=2))
    store.write_task(request(waiting, "write.waiting", 2, current_run=scope))
    database = tmp_path / "tasks.sqlite"

    with sqlite3.connect(database) as connection:
        first_request = connection.execute(
            "SELECT request_json, receipt_json, write_id, storage_revision "
            "FROM write_receipts WHERE storage_revision=1"
        ).fetchone()
        connection.execute("DELETE FROM write_receipts WHERE storage_revision=1")
    with pytest.raises(StorageCorruptionError):
        store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id))
    with pytest.raises(StorageCorruptionError):
        store.get_task_revision(TaskKey(project_id=task.project_id, task_id=task.task_id), 3)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO write_receipts(project_id, task_id, write_id, storage_revision, "
            "request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?)",
            (
                task.project_id,
                task.task_id,
                first_request[2],
                first_request[3],
                first_request[0],
                first_request[1],
            ),
        )
        connection.execute(
            "UPDATE task_heads SET write_id='write.missing' WHERE project_id=? AND task_id=?",
            (task.project_id, task.task_id),
        )
    with pytest.raises(StorageCorruptionError):
        store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id))


@pytest.mark.parametrize("column", ("request_json", "receipt_json"))
def test_oversized_stored_metadata_is_rejected_before_receipt_payload_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, column: str
) -> None:
    config, _, _, store = setup_stores(tmp_path)
    task = make_task(config)
    receipt = store.write_task(request(task, "write.pending", None))
    database = tmp_path / "tasks.sqlite"
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA ignore_check_constraints=ON")
    connection.execute(
        f"UPDATE write_receipts SET {column}=? WHERE write_id=?",
        ("x" * (1_048_577), receipt.write_id),
    )
    connection.commit()
    connection.close()

    statements: list[str] = []
    original_connect = sqlite3.connect

    class ObservedConnection(sqlite3.Connection):
        def set_trace_callback(self, callback: Callable[[str], object] | None) -> None:
            def observe(statement: str) -> None:
                statements.append(statement)
                if callback is not None:
                    callback(statement)

            super().set_trace_callback(observe)

    def observed_connect(database: str | Path, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        return original_connect(database, *args, factory=ObservedConnection, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    with pytest.raises(StorageCorruptionError):
        store.get_task(receipt.stored.key)
    payload_reads = [
        statement for statement in statements if "SELECT request_json, receipt_json" in statement
    ]
    assert not payload_reads


def test_oversized_new_request_is_rejected_without_task_mutation(tmp_path: Path) -> None:
    config, _, _, store = setup_stores(tmp_path)
    task = make_task(config, goal="x" * 1_048_577)
    with pytest.raises(ValueError, match="exceeds the storage bound"):
        store.write_task(request(task, "write.oversized", None))
    assert store.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id)) is None


def test_sqlite_busy_is_unavailable_and_unknown_format_is_unchanged(tmp_path: Path) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    pending = make_task(config)
    short = SQLiteTaskStore(
        tmp_path / "tasks.sqlite", store._configuration_store, execution, timeout=0.05
    )
    blocker = sqlite3.connect(tmp_path / "tasks.sqlite", isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(StorageUnavailable):
            short.write_task(request(pending, "write.pending", None))
    finally:
        blocker.rollback()
        blocker.close()

    foreign_path = tmp_path / "foreign.sqlite"
    with sqlite3.connect(foreign_path) as connection:
        connection.execute("CREATE TABLE foreign_data(value TEXT)")
        connection.execute("INSERT INTO foreign_data VALUES ('kept')")
    before = foreign_path.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteTaskStore(foreign_path, store._configuration_store, execution)
    assert foreign_path.read_bytes() == before


def test_sqlite_full_error_is_unavailable_and_sanitized(tmp_path: Path) -> None:
    database = tmp_path / "full.sqlite"
    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA page_size=512")
        connection.execute("CREATE TABLE payloads(value BLOB NOT NULL)")
        connection.execute("PRAGMA max_page_count=2")
        with pytest.raises(sqlite3.OperationalError) as caught:
            for _ in range(100):
                connection.execute("INSERT INTO payloads VALUES (?)", (bytes(512),))
                connection.commit()
    finally:
        connection.close()

    assert caught.value.sqlite_errorcode is not None
    assert caught.value.sqlite_errorcode & 0xFF == sqlite3.SQLITE_FULL
    with pytest.raises(StorageUnavailable) as unavailable:
        SQLiteTaskStore._raise_database_error(caught.value)
    assert str(caught.value) not in str(unavailable.value)


def test_concurrent_first_open_and_expected_head_writers_are_serialized(tmp_path: Path) -> None:
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    config.save_project_revision(snapshot().project, None)
    config.save_snapshot(snapshot())
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    task = make_task(snapshot())
    scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.main")
    prepare_run(execution, snapshot(), scope)
    barrier = Barrier(2)

    def construct(_: int) -> SQLiteTaskStore:
        barrier.wait()
        return SQLiteTaskStore(tmp_path / "tasks.sqlite", config, execution)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = tuple(pool.map(construct, (1, 2)))
    assert isinstance(first, SQLiteTaskStore)
    assert isinstance(second, SQLiteTaskStore)
    initial = first.write_task(request(task, "write.pending", None))
    running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
    barrier = Barrier(2)

    def compete(write_id: str) -> str:
        contender = SQLiteTaskStore(tmp_path / "tasks.sqlite", config, execution)
        barrier.wait()
        try:
            contender.write_task(request(running, write_id, 1, current_run=scope))
            return "won"
        except TaskStoreConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(compete, ("write.race.a", "write.race.b")))
    assert sorted(results) == ["conflict", "won"]
    current = first.get_task(initial.stored.key)
    assert current is not None and current.storage_revision == 2


@pytest.mark.parametrize(
    ("write_kind", "exit_mode", "expected_revision"),
    (
        ("initial", "before", None),
        ("initial", "after", 1),
        ("later", "before", 1),
        ("later", "after", 2),
    ),
)
def test_child_exit_around_actual_task_commit_is_atomic(
    tmp_path: Path, write_kind: str, exit_mode: str, expected_revision: int | None
) -> None:
    config, _, execution, store = setup_stores(tmp_path)
    task = make_task(config)
    if write_kind == "later":
        scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.child")
        prepare_run(execution, config, scope)
        store.write_task(request(task, "write.initial", None))
        running = task_update(task, state="RUNNING", updated_at=NOW + timedelta(seconds=1))
        write_request = request(running, "write.child", 1, current_run=scope)
    else:
        write_request = request(task, "write.child", None)
    child = r"""
import os, sqlite3, sys
from pathlib import Path
from agent_harness.state import (
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteTaskStore,
    TaskWriteRequest,
)
original_connect = sqlite3.connect
mode = sys.argv[3]
class ExitConnection(sqlite3.Connection):
    def commit(self):
        if mode == "before": os._exit(71)
        super().commit()
        os._exit(72)
def connect(*args, **kwargs):
    if str(args[0]) == sys.argv[5]:
        kwargs["factory"] = ExitConnection
    return original_connect(*args, **kwargs)
sqlite3.connect = connect
configuration = SQLiteConfigurationStore(Path(sys.argv[1]))
execution = SQLiteExecutionStore(Path(sys.argv[2]), configuration)
store = SQLiteTaskStore(Path(sys.argv[5]), configuration, execution)
store.write_task(TaskWriteRequest.model_validate_json(sys.argv[6]))
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            child,
            str(tmp_path / "configuration.sqlite"),
            str(tmp_path / "execution.sqlite"),
            exit_mode,
            write_kind,
            str(tmp_path / "tasks.sqlite"),
            write_request.model_dump_json(),
        ],
        timeout=15,
        check=False,
    )
    assert result.returncode == (72 if exit_mode == "after" else 71)
    reopened = SQLiteTaskStore(
        tmp_path / "tasks.sqlite", store._configuration_store, store._execution_store
    )
    found = reopened.get_task(TaskKey(project_id=task.project_id, task_id=task.task_id))
    assert (found.storage_revision if found is not None else None) == expected_revision
    if found is not None:
        receipt = reopened.get_task_revision(found.key, found.storage_revision)
        expected_write_id = "write.child" if exit_mode == "after" else "write.initial"
        assert receipt is not None and receipt.write_id == expected_write_id
