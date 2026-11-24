from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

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
    ProviderEventBatch,
    ProviderExecutionRequest,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.core import (
    ArtifactCriterionResult,
    ArtifactExpectation,
    ArtifactPublication,
    ArtifactPublicationConflict,
    ArtifactPublicationError,
    ArtifactPublicationIneligible,
    EvaluationValidationError,
    FixtureEvaluationPlan,
    OfflineRunDriver,
    TaskEvaluationReport,
    decode_evaluation_report,
    encode_evaluation_report,
    evaluate_fixture_task,
    publish_evaluation_report,
    publish_result_artifact,
    task_evaluation_input_sha256,
)
from agent_harness.providers import (
    ActionPolicyDecision,
    FakeProviderAdapter,
    ProviderAdapterResult,
)
from agent_harness.state import (
    ArtifactContentConflict,
    ExecutionStoreConflict,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    ProviderInvocationPlan,
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskWriteReceipt,
    TaskWriteRequest,
    artifact_locator,
    read_verified_artifact,
)

BASE = datetime(2026, 3, 1, 12, tzinfo=UTC)
RUN_CREATED = BASE - timedelta(seconds=150)
TASK_CREATED = BASE - timedelta(minutes=3)
RESULT_AT = BASE + timedelta(minutes=1)
EVALUATED_AT = BASE + timedelta(minutes=2)
REPORT_AT = BASE + timedelta(minutes=3)
RESULT_BYTES = b"result bytes for the fixture task\n"
WORKER = Path(__file__).resolve().parent.parent / "artifact_publication_crash_worker.py"
_RAW_CONNECT = sqlite3.connect


def fixed_clock() -> datetime:
    return BASE + timedelta(days=1)


def early_clock() -> datetime:
    return BASE


@dataclass
class Env:
    root: Path
    paths: dict[str, Path]
    config: ConfigurationSnapshot
    execution_store: SQLiteExecutionStore
    invocation_store: SQLiteProviderInvocationStore
    content_store: SQLiteArtifactContentStore
    task_store: SQLiteTaskStore
    scope: RunScope
    key: TaskKey
    plan: ProviderInvocationPlan
    evaluation_plan: FixtureEvaluationPlan
    driver: OfflineRunDriver | None

    @property
    def reference(self) -> ArtifactReference:
        return ArtifactReference(artifact_id="artifact.result", scope=self.scope)

    @property
    def record(self) -> ArtifactRecord:
        return make_record(self.scope)

    def stores(self) -> dict[str, Any]:
        return {
            "task_key": self.key,
            "task_store": self.task_store,
            "execution_store": self.execution_store,
            "content_store": self.content_store,
            "invocation_history": self.invocation_store,
        }


def make_config() -> ConfigurationSnapshot:
    identity = FakeProviderAdapter.identity
    project = ProjectDefinition(
        project_id="project.publish",
        config_revision=1,
        name="Publication fixture",
        workspace_ref="fixture-workspace",
        project_type="test",
        enabled_role_ids=("role.publish",),
        enabled_agent_ids=("agent.publish",),
    )
    role = RoleDefinition(role_id="role.publish", revision=1, name="Fixture role")
    profile = AccountProfile(
        profile_id="profile.publish",
        revision=1,
        name="Fixture profile",
        provider_id=identity.provider_id,
    )
    agent = AgentDefinition(
        agent_id="agent.publish",
        revision=1,
        name="Fixture agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=identity.provider_id,
        profile_id=profile.profile_id,
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.publish",
        created_at=BASE - timedelta(minutes=5),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.publish", revision=1, text="Harness fixture instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_journal_task(config: ConfigurationSnapshot, **changes: Any) -> TaskRecord:
    values: dict[str, Any] = {
        "project_id": config.project.project_id,
        "task_id": "task.publish",
        "snapshot_id": config.snapshot_id,
        "goal": "Publish and evaluate fixture bytes.",
        "constraints": ("No external effects.",),
        "acceptance_criteria": ("Result bytes match the fixture.",),
        "state": "PENDING",
        "created_at": TASK_CREATED,
        "updated_at": TASK_CREATED,
    }
    values.update(changes)
    return TaskRecord.model_validate(values)


def build_attempt_parts(
    config: ConfigurationSnapshot, scope: RunScope
) -> tuple[StepRecord, AttemptRecord, ActionIntent, ProviderInvocationPlan]:
    identity = FakeProviderAdapter.identity
    step = StepRecord(
        step_id="step.publish",
        scope=scope,
        description="Run the fake adapter",
        agent_id="agent.publish",
        state="RUNNING",
        created_at=RUN_CREATED,
        updated_at=RUN_CREATED,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.publish",
        scope=scope,
        step_id=step.step_id,
        agent_id="agent.publish",
        provider_id=identity.provider_id,
        profile_id="profile.publish",
        attempt_number=1,
        outcome="RUNNING",
        created_at=RUN_CREATED,
        updated_at=RUN_CREATED,
        started_at=RUN_CREATED,
    )
    intent = ActionIntent(
        action_id="action.publish",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id="agent.publish",
        snapshot_id=config.snapshot_id,
        operation="fake.write",
        target="fixture-counter",
        arguments_json='{"amount":1}',
    )
    request = ProviderExecutionRequest(
        request_id="request.publish",
        snapshot_id=config.snapshot_id,
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id="agent.publish",
        profile_id="profile.publish",
        provider=identity,
        instructions="Explicit test-only request",
        workspace_ref=config.project.workspace_ref,
        timeout_seconds=30,
        required_capability_ids=("execution.fake_fixture",),
    )
    return step, attempt, intent, ProviderInvocationPlan(request=request, actions=(intent,))


def build_bundle(
    config: ConfigurationSnapshot, scope: RunScope, *, with_attempt: bool
) -> ExecutionBundle:
    journal = make_journal_task(config)
    bundled_task = journal.model_copy(update={"updated_at": RUN_CREATED})
    run = RunRecord(
        scope=scope,
        snapshot_id=config.snapshot_id,
        state="PENDING",
        created_at=RUN_CREATED,
        updated_at=RUN_CREATED,
    )
    if not with_attempt:
        return ExecutionBundle(snapshot=config, task=bundled_task, run=run)
    step, attempt, intent, _ = build_attempt_parts(config, scope)
    return ExecutionBundle(
        snapshot=config,
        task=bundled_task,
        run=run,
        steps=(step,),
        attempts=(attempt,),
        actions=(ActionRecord(intent=intent, created_at=RUN_CREATED, updated_at=RUN_CREATED),),
    )


def make_record(
    scope: RunScope,
    artifact_id: str = "artifact.result",
    content: bytes = RESULT_BYTES,
    created_at: datetime = RESULT_AT,
    media_type: str = "text/plain",
) -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=artifact_id,
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type=media_type,
        created_at=created_at,
    )


def make_env(
    tmp_path: Path,
    *,
    attempts: bool = False,
    start: bool = True,
    pin: bool = True,
    driver: bool = False,
) -> Env:
    root = tmp_path / "env"
    root.mkdir()
    drv: OfflineRunDriver | None = None
    if driver:
        state = root / "state"
        state.mkdir()
        drv = OfflineRunDriver(state, fixture_test_only=True)
        configuration_store: Any = drv.configuration_store
        execution_store: Any = drv.execution_store
        invocation_store: Any = drv.invocation_store
        state_paths = {
            "configuration": state / "configuration.sqlite",
            "execution": state / "execution.sqlite",
            "invocations": state / "invocations.sqlite",
        }
    else:
        configuration_store = SQLiteConfigurationStore(root / "configuration.sqlite")
        execution_store = SQLiteExecutionStore(root / "execution.sqlite", configuration_store)
        invocation_store = SQLiteProviderInvocationStore(
            root / "invocations.sqlite", execution_store
        )
        state_paths = {
            "configuration": root / "configuration.sqlite",
            "execution": root / "execution.sqlite",
            "invocations": root / "invocations.sqlite",
        }
    config = make_config()
    configuration_store.save_project_revision(config.project, None)
    configuration_store.save_snapshot(config)
    scope = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.publish")
    execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id="write.fixture",
            bundle=build_bundle(config, scope, with_attempt=attempts),
            expected_revision=None,
        )
    )
    content_store = SQLiteArtifactContentStore(root / "artifacts.sqlite")
    task_store = SQLiteTaskStore(root / "tasks.sqlite", configuration_store, execution_store)

    pending = make_journal_task(config)
    with_reference = pending.model_copy(
        update={
            "result_artifact_refs": (ArtifactReference(artifact_id="artifact.result", scope=scope),)
        }
    )
    expectation = ArtifactExpectation(
        criterion_index=0,
        reference=ArtifactReference(artifact_id="artifact.result", scope=scope),
        expected_sha256=hashlib.sha256(RESULT_BYTES).hexdigest(),
        expected_byte_count=len(RESULT_BYTES),
    )
    evaluation_plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(with_reference),
        expectations=(expectation,),
    )
    task_store.write_task(
        TaskWriteRequest(
            write_id="task.pending",
            task=pending,
            current_run=None,
            evaluation_plan_sha256=evaluation_plan.plan_sha256 if pin else None,
            reason="Create fixture Task.",
            expected_revision=None,
        )
    )
    if start:
        running = pending.model_copy(update={"state": "RUNNING", "updated_at": BASE})
        task_store.write_task(
            TaskWriteRequest(
                write_id="task.running",
                task=running,
                current_run=scope,
                evaluation_plan_sha256=evaluation_plan.plan_sha256 if pin else None,
                reason="Start fixture Task.",
                expected_revision=1,
            )
        )
    _, _, _, plan = build_attempt_parts(config, scope)
    paths = {
        **state_paths,
        "artifacts": root / "artifacts.sqlite",
        "tasks": root / "tasks.sqlite",
    }
    return Env(
        root=root,
        paths=paths,
        config=config,
        execution_store=execution_store,
        invocation_store=invocation_store,
        content_store=content_store,
        task_store=task_store,
        scope=scope,
        key=TaskKey(project_id="project.publish", task_id="task.publish"),
        plan=plan,
        evaluation_plan=evaluation_plan,
        driver=drv,
    )


def fingerprint(env: Env) -> dict[str, tuple[str, dict[str, int]]]:
    result: dict[str, tuple[str, dict[str, int]]] = {}
    for name, path in env.paths.items():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        connection = _RAW_CONNECT(f"file:{path}?mode=ro", uri=True)
        try:
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
            ]
            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in tables
            }
        finally:
            connection.close()
        result[name] = (digest, counts)
    return result


def publish(
    env: Env,
    record: ArtifactRecord | None = None,
    content: bytes = RESULT_BYTES,
    *,
    clock: Callable[[], datetime] | None = fixed_clock,
    **overrides: Any,
) -> ArtifactPublication:
    arguments = {**env.stores(), **overrides}
    return publish_result_artifact(
        record if record is not None else env.record, content, clock=clock, **arguments
    )


def make_report(env: Env, evaluated_at: datetime = EVALUATED_AT) -> TaskEvaluationReport:
    head = env.task_store.get_task(env.key)
    assert head is not None
    return evaluate_fixture_task(
        head.task,
        env.evaluation_plan,
        env.execution_store,
        env.content_store,
        evaluated_at=evaluated_at,
        fixture_test_only=True,
    )


def publish_report(
    env: Env,
    report: TaskEvaluationReport,
    *,
    artifact_id: str = "artifact.report",
    created_at: datetime = REPORT_AT,
    clock: Callable[[], datetime] | None = fixed_clock,
    **overrides: Any,
) -> ArtifactPublication:
    arguments = {"fixture_test_only": True, **env.stores(), **overrides}
    return publish_evaluation_report(
        report, artifact_id=artifact_id, created_at=created_at, clock=clock, **arguments
    )


def head_bundle(env: Env) -> StoredExecutionBundle:
    stored = env.execution_store.get_run_bundle(env.scope)
    assert stored is not None
    return stored


def head_task(env: Env) -> StoredTaskRecord:
    stored = env.task_store.get_task(env.key)
    assert stored is not None
    return stored


def rewrite_run(env: Env, mutate: Callable[[dict[str, Any]], None]) -> ExecutionWriteReceipt:
    head = head_bundle(env)
    data = head.bundle.model_dump(mode="python")
    mutate(data)
    return env.execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id=f"test.run.{head.storage_revision + 1}",
            bundle=ExecutionBundle.model_validate(data),
            expected_revision=head.storage_revision,
        )
    )


def set_checkpoint(env: Env) -> None:
    def mutate(data: dict[str, Any]) -> None:
        data["run"]["checkpoint_ref"] = "checkpoint.fixture"

    rewrite_run(env, mutate)


def append_attempt(env: Env) -> None:
    full = build_bundle(env.config, env.scope, with_attempt=True)
    head = head_bundle(env)
    env.execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id=f"test.step.{head.storage_revision + 1}",
            bundle=full.model_copy(update={"attempts": (), "actions": ()}),
            expected_revision=head.storage_revision,
        )
    )
    head = head_bundle(env)
    env.execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id=f"test.attempt.{head.storage_revision + 1}",
            bundle=full,
            expected_revision=head.storage_revision,
        )
    )


def transition_task(env: Env, state: str) -> TaskWriteReceipt:
    head = head_task(env)
    task = head.task.model_copy(
        update={"state": state, "updated_at": head.task.updated_at + timedelta(seconds=1)}
    )
    return env.task_store.write_task(
        TaskWriteRequest(
            write_id=f"test.task.{head.storage_revision + 1}",
            task=TaskRecord.model_validate(task.model_dump(mode="python")),
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Test transition.",
            expected_revision=head.storage_revision,
        )
    )


def register_invocation(env: Env, phase: str) -> None:
    env.invocation_store.register_invocation(env.plan)
    if phase in {"DISPATCHED", "RECEIVED"}:
        env.invocation_store.mark_dispatched(env.plan.key)
    if phase == "RECEIVED":
        env.invocation_store.record_response(
            env.plan.key,
            ProviderAdapterResult(exchange=ProviderEventBatch(request=env.plan.request)),
        )


async def allow_action(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="fixture allowed")


class ExplodingStore:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"store was called: {name}")


class RacyExecutionStore:
    """Delegating store that runs a hook right after a numbered get_run_bundle returns."""

    def __init__(self, inner: SQLiteExecutionStore, hooks: dict[int, Callable[[], object]]) -> None:
        self.inner = inner
        self.hooks = hooks
        self.gets = 0

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
        self.gets += 1
        result = self.inner.get_run_bundle(scope)
        hook = self.hooks.get(self.gets)
        if hook is not None:
            hook()
        return result

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        return self.inner.get_artifact(reference)

    def write_run_bundle(self, request: ExecutionWriteRequest) -> ExecutionWriteReceipt:
        return self.inner.write_run_bundle(request)


class RacyTaskStore:
    def __init__(self, inner: SQLiteTaskStore, hooks: dict[int, Callable[[], object]]) -> None:
        self.inner = inner
        self.hooks = hooks
        self.gets = 0

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        self.gets += 1
        result = self.inner.get_task(key)
        hook = self.hooks.get(self.gets)
        if hook is not None:
            hook()
        return result

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None:
        return self.inner.get_task_revision(key, revision)

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt:
        return self.inner.write_task(request)


# ---------------------------------------------------------------------------
# Result publication
# ---------------------------------------------------------------------------


def test_result_publication_end_to_end_and_exact_reinvocation(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    before_bundle = head_bundle(env)
    before_task = head_task(env)

    publication = publish(env)

    assert publication.category == "RESULT"
    assert publication.reference == env.reference
    assert publication.record == env.record
    assert publication.run_storage_revision == before_bundle.storage_revision + 1
    assert publication.task_storage_revision == before_task.storage_revision + 1
    assert ArtifactPublication.model_validate_json(publication.model_dump_json()) == publication
    with pytest.raises(ValidationError):
        ArtifactPublication.model_validate(publication.model_dump() | {"run_storage_revision": 0})
    assert read_verified_artifact(env.reference, env.execution_store, env.content_store) == (
        RESULT_BYTES
    )

    bundle = head_bundle(env)
    assert bundle.bundle.artifacts == (env.record,)
    assert bundle.bundle.run.updated_at == RESULT_AT
    assert bundle.bundle.task.updated_at == RESULT_AT
    old = before_bundle.bundle.model_dump(mode="python")
    new = bundle.bundle.model_dump(mode="python")
    for data in (old, new):
        data["run"].pop("updated_at")
        data["task"].pop("updated_at")
        data.pop("artifacts")
    assert old == new

    task = head_task(env)
    assert task.task.state == "RUNNING"
    assert task.current_run == env.scope
    assert task.task.result_artifact_refs == (env.reference,)
    assert task.task.validation_artifact_refs == ()
    assert task.task.updated_at == RESULT_AT
    assert task.task.finished_at is None
    assert task.evaluation_plan_sha256 == before_task.evaluation_plan_sha256
    receipt = env.task_store.get_task_revision(env.key, task.storage_revision)
    assert receipt is not None and receipt.reason == "Result artifact reference published."

    snapshot = fingerprint(env)
    again = publish(env)
    assert again == publication
    assert fingerprint(env) == snapshot


def test_second_artifact_appends_after_the_first_in_both_stores(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    publish(env)
    second_bytes = b"second"
    second = make_record(
        env.scope, "artifact.second", second_bytes, RESULT_AT + timedelta(seconds=30)
    )
    publication = publish(env, second, second_bytes)
    assert publication.run_storage_revision == 3
    assert publication.task_storage_revision == 4
    assert head_bundle(env).bundle.artifacts == (env.record, second)
    assert head_task(env).task.result_artifact_refs == (
        env.reference,
        ArtifactReference(artifact_id="artifact.second", scope=env.scope),
    )
    assert head_bundle(env).bundle.run.updated_at == RESULT_AT + timedelta(seconds=30)


def test_publication_is_scoped_to_the_selected_run_and_labels_do_not_collide(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    other_scope = RunScope(
        project_id=env.scope.project_id, task_id=env.scope.task_id, run_id="run.other"
    )
    other_bytes = b"other run bytes"
    other_record = make_record(other_scope, content=other_bytes)
    other_data = build_bundle(env.config, other_scope, with_attempt=False).model_dump(mode="python")
    other_data["run"]["updated_at"] = RESULT_AT
    other_data["task"]["updated_at"] = RESULT_AT
    other_data["artifacts"] = [other_record.model_dump(mode="python")]
    env.execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id="write.other",
            bundle=ExecutionBundle.model_validate(other_data),
            expected_revision=None,
        )
    )
    other_run_bundle = env.execution_store.get_run_bundle(other_scope)
    env.content_store.save_artifact(other_record, other_bytes)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env, other_record, other_bytes)
    assert fingerprint(env) == snapshot

    publication = publish(env)
    assert publication.reference.scope == env.scope
    assert env.execution_store.get_run_bundle(other_scope) == other_run_bundle
    assert read_verified_artifact(
        ArtifactReference(artifact_id="artifact.result", scope=other_scope),
        env.execution_store,
        env.content_store,
    ) == (other_bytes)
    assert read_verified_artifact(env.reference, env.execution_store, env.content_store) == (
        RESULT_BYTES
    )


def test_default_clock_accepts_past_and_rejects_far_future_created_at(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    future = make_record(env.scope, created_at=datetime(2999, 1, 1, tzinfo=UTC))
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env, future, clock=None)
    assert fingerprint(env) == snapshot
    assert publish(env, clock=None).category == "RESULT"


@pytest.mark.parametrize("bad", ("naive", "text"))
def test_clock_must_return_an_aware_datetime(tmp_path: Path, bad: str) -> None:
    env = make_env(tmp_path)
    snapshot = fingerprint(env)
    clock: Any = (lambda: datetime(2030, 1, 1)) if bad == "naive" else (lambda: "now")
    with pytest.raises(ValueError):
        publish(env, clock=clock)
    assert fingerprint(env) == snapshot


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def _missing_task(env: Env) -> dict[str, Any]:
    return {"task_key": TaskKey(project_id="project.publish", task_id="task.missing")}


def _terminal_run(env: Env) -> dict[str, Any]:
    def mutate(data: dict[str, Any]) -> None:
        data["run"]["state"] = "FAILED"
        data["run"]["finished_at"] = BASE
        data["run"]["updated_at"] = BASE
        data["task"]["updated_at"] = BASE

    rewrite_run(env, mutate)
    return {}


def _early(env: Env) -> dict[str, Any]:
    return {"record": make_record(env.scope, created_at=RUN_CREATED - timedelta(seconds=1))}


def _future(env: Env) -> dict[str, Any]:
    return {"clock": early_clock}


def _wrong_run(env: Env) -> dict[str, Any]:
    scope = RunScope(
        project_id=env.scope.project_id, task_id=env.scope.task_id, run_id="run.elsewhere"
    )
    return {"record": make_record(scope)}


def _checkpoint_without_attempts(env: Env) -> dict[str, Any]:
    set_checkpoint(env)
    return {}


@pytest.mark.parametrize(
    ("name", "env_options", "prepare"),
    (
        ("missing task", {}, _missing_task),
        ("pending task", {"start": False}, lambda env: {}),
        ("terminal run", {}, _terminal_run),
        ("early created_at", {}, _early),
        ("future created_at", {}, _future),
        ("wrong run", {}, _wrong_run),
        ("zero attempts with checkpoint", {}, _checkpoint_without_attempts),
    ),
)
def test_ineligible_requests_write_nothing(
    tmp_path: Path,
    name: str,
    env_options: dict[str, Any],
    prepare: Callable[[Env], dict[str, Any]],
) -> None:
    env = make_env(tmp_path, **env_options)
    overrides = prepare(env)
    record = overrides.pop("record", None)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env, record, **overrides)
    assert fingerprint(env) == snapshot, name


def test_failed_prestart_task_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path, start=False)
    head = head_task(env)
    finished = head.task.updated_at + timedelta(seconds=1)
    env.task_store.write_task(
        TaskWriteRequest(
            write_id="test.task.failed",
            task=head.task.model_copy(
                update={"state": "FAILED", "updated_at": finished, "finished_at": finished}
            ),
            current_run=None,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Test failure.",
            expected_revision=head.storage_revision,
        )
    )
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env)
    assert fingerprint(env) == snapshot


@pytest.mark.parametrize("state", ("WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"))
def test_waiting_and_recovering_tasks_accept_result_publication(tmp_path: Path, state: str) -> None:
    env = make_env(tmp_path)
    transition_task(env, state)
    assert publish(env).category == "RESULT"
    assert head_task(env).task.state == state


@pytest.mark.parametrize(
    ("name", "checkpoint", "phase", "eligible"),
    (
        ("no checkpoint, no invocation", False, None, False),
        ("checkpoint, no invocation", True, None, False),
        ("checkpoint, planned", True, "PLANNED", False),
        ("checkpoint, dispatched", True, "DISPATCHED", False),
        ("received, no checkpoint", False, "RECEIVED", False),
        ("received with incomplete response and checkpoint", True, "RECEIVED", True),
    ),
)
def test_settled_execution_rule_for_runs_with_attempts(
    tmp_path: Path, name: str, checkpoint: bool, phase: str | None, eligible: bool
) -> None:
    env = make_env(tmp_path, attempts=True)
    if checkpoint:
        set_checkpoint(env)
    if phase is not None:
        register_invocation(env, phase)
    snapshot = fingerprint(env)
    if eligible:
        assert publish(env).category == "RESULT"
        run_head = head_bundle(env)
        assert run_head.bundle.run.checkpoint_ref == "checkpoint.fixture"
        assert (
            run_head.bundle.attempts
            == build_bundle(env.config, env.scope, with_attempt=True).attempts
        )
    else:
        with pytest.raises(ArtifactPublicationIneligible):
            publish(env)
        assert fingerprint(env) == snapshot, name


@pytest.mark.parametrize(
    ("record_change", "content", "error"),
    (
        ("bad_digest", RESULT_BYTES, ValueError),
        ("bad_count", RESULT_BYTES, ValueError),
        ("bad_locator", RESULT_BYTES, ValueError),
        ("ok", b"different bytes", ValueError),
        ("ok", "text", TypeError),
        ("not_record", RESULT_BYTES, TypeError),
    ),
)
def test_invalid_input_is_rejected_before_any_store_call(
    tmp_path: Path, record_change: str, content: Any, error: type[Exception]
) -> None:
    env = make_env(tmp_path)
    base = env.record
    record: Any
    if record_change == "bad_digest":
        record = base.model_copy(update={"content_sha256": "0" * 64})
    elif record_change == "bad_count":
        record = base.model_copy(update={"byte_count": base.byte_count + 1})
    elif record_change == "bad_locator":
        record = base.model_copy(update={"locator": "harness-artifact:sha256:" + "1" * 64})
    elif record_change == "not_record":
        record = {"artifact_id": "artifact.result"}
    else:
        record = base
    snapshot = fingerprint(env)
    explode = ExplodingStore()
    with pytest.raises(error):
        publish_result_artifact(
            record,
            content,
            task_key=env.key,
            task_store=cast(Any, explode),
            execution_store=cast(Any, explode),
            content_store=cast(Any, explode),
            invocation_history=cast(Any, explode),
            clock=fixed_clock,
        )
    assert fingerprint(env) == snapshot


def test_invalid_task_key_and_over_bound_content_write_nothing(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    snapshot = fingerprint(env)
    with pytest.raises(TypeError):
        publish(env, task_key=("project.publish", "task.publish"))
    big = b"x" * (1_048_576 + 1)
    with pytest.raises(ValueError):
        publish(env, make_record(env.scope, content=big), big)
    assert fingerprint(env) == snapshot


# ---------------------------------------------------------------------------
# Conflicts, races and the F1 window
# ---------------------------------------------------------------------------


def test_same_id_with_different_record_conflicts_in_every_state(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    publish(env)
    other_bytes = b"other bytes"
    changed = make_record(env.scope, content=other_bytes)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationConflict):
        publish(env, changed, other_bytes)
    assert fingerprint(env) == snapshot


def test_run_history_record_without_task_reference_conflicts_on_different_record(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    original = env.record
    env.content_store.save_artifact(original, RESULT_BYTES)

    def mutate(data: dict[str, Any]) -> None:
        data["artifacts"] = [original.model_dump(mode="python")]
        data["run"]["updated_at"] = RESULT_AT
        data["task"]["updated_at"] = RESULT_AT

    rewrite_run(env, mutate)
    other_bytes = b"other bytes"
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationConflict):
        publish(env, make_record(env.scope, content=other_bytes), other_bytes)
    assert fingerprint(env) == snapshot
    assert publish(env).task_storage_revision == head_task(env).storage_revision


def test_different_bytes_under_an_orphan_content_key_conflict_without_further_writes(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    orphan_bytes = b"orphan"
    env.content_store.save_artifact(make_record(env.scope, content=orphan_bytes), orphan_bytes)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactContentConflict):
        publish(env)
    assert fingerprint(env) == snapshot


def test_reference_in_the_other_category_is_rejected_in_both_directions(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    snapshot = fingerprint(env)
    # A result reference cannot be re-published as a validation artifact.
    with pytest.raises(ArtifactPublicationConflict):
        publish_report(env, report, artifact_id="artifact.result")
    assert fingerprint(env) == snapshot

    publication = publish_report(env, report)
    assert publication.category == "VALIDATION"
    report_record = publication.record
    snapshot = fingerprint(env)
    # A validation reference cannot be re-published as a result artifact.
    with pytest.raises(ArtifactPublicationConflict):
        publish(env, report_record, encode_evaluation_report(report))
    assert fingerprint(env) == snapshot


def test_lost_run_cas_race_is_a_conflict_and_reinvocation_completes(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    interfering = make_record(env.scope, "artifact.racer", b"racer", RESULT_AT)
    env.content_store.save_artifact(interfering, b"racer")

    def race() -> None:
        def mutate(data: dict[str, Any]) -> None:
            data["artifacts"] = [interfering.model_dump(mode="python")]
            data["run"]["updated_at"] = RESULT_AT
            data["task"]["updated_at"] = RESULT_AT

        rewrite_run(env, mutate)

    racy = RacyExecutionStore(env.execution_store, {2: race})
    with pytest.raises(ArtifactPublicationConflict) as raised:
        publish(env, execution_store=racy)
    assert isinstance(raised.value.__cause__, ExecutionStoreConflict)
    assert [item.artifact_id for item in head_bundle(env).bundle.artifacts] == ["artifact.racer"]
    assert head_task(env).task.result_artifact_refs == ()

    assert publish(env).category == "RESULT"
    assert [item.artifact_id for item in head_bundle(env).bundle.artifacts] == [
        "artifact.racer",
        "artifact.result",
    ]
    assert head_task(env).task.result_artifact_refs == (env.reference,)


def test_lost_task_cas_race_is_a_conflict_and_reinvocation_completes(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    racy = RacyTaskStore(env.task_store, {2: lambda: transition_task(env, "WAITING_FOR_QUOTA")})
    with pytest.raises(ArtifactPublicationConflict) as raised:
        publish(env, task_store=racy)
    assert raised.value.__cause__ is not None
    assert head_task(env).task.state == "WAITING_FOR_QUOTA"
    assert head_task(env).task.result_artifact_refs == ()
    assert head_bundle(env).bundle.artifacts == (env.record,)

    assert publish(env).task_storage_revision == head_task(env).storage_revision
    assert head_task(env).task.result_artifact_refs == (env.reference,)
    assert len(head_bundle(env).bundle.artifacts) == 1
    assert head_task(env).task.state == "WAITING_FOR_QUOTA"


def _bridge_projects_after(env: Env) -> None:
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True)
    observation = asyncio.run(env.driver.run(env.plan, adapter, authorizer=allow_action))
    assert observation.status == "RECEIVED"
    assert adapter.effect_calls == 1
    run = head_bundle(env).bundle.run
    assert run.checkpoint_ref == observation.checkpoint_ref


def test_f1_window_attempt_appended_after_eligibility_is_refused_and_bridge_projects(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, driver=True)
    racy = RacyExecutionStore(env.execution_store, {1: lambda: append_attempt(env)})
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env, execution_store=racy)
    bundle = head_bundle(env)
    assert bundle.storage_revision == 3
    assert bundle.bundle.artifacts == ()
    assert bundle.bundle.run.checkpoint_ref is None
    assert head_task(env).task.result_artifact_refs == ()
    # The only residue is safe orphan content bytes.
    assert env.content_store.read_artifact(env.record) == RESULT_BYTES

    _bridge_projects_after(env)
    assert head_bundle(env).storage_revision == 4
    assert publish(env).category == "RESULT"
    assert head_bundle(env).bundle.attempts == bundle.bundle.attempts


def test_f1_window_attempt_appended_after_reload_loses_the_cas_and_bridge_projects(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, driver=True)
    racy = RacyExecutionStore(env.execution_store, {2: lambda: append_attempt(env)})
    with pytest.raises(ArtifactPublicationConflict) as raised:
        publish(env, execution_store=racy)
    assert isinstance(raised.value.__cause__, ExecutionStoreConflict)
    bundle = head_bundle(env)
    assert bundle.storage_revision == 3
    assert bundle.bundle.artifacts == ()

    _bridge_projects_after(env)
    assert head_bundle(env).storage_revision == 4
    assert publish(env).category == "RESULT"


# ---------------------------------------------------------------------------
# Evaluation report publication
# ---------------------------------------------------------------------------


def golden_report() -> TaskEvaluationReport:
    reference = ArtifactReference(
        artifact_id="artifact.golden",
        scope=RunScope(project_id="project.golden", task_id="task.golden", run_id="run.golden"),
    )
    digest = hashlib.sha256(b"golden").hexdigest()
    expectation = ArtifactExpectation(
        criterion_index=0, reference=reference, expected_sha256=digest, expected_byte_count=6
    )
    plan = FixtureEvaluationPlan(
        test_only=True, task_input_sha256="1" * 64, expectations=(expectation,)
    )
    return TaskEvaluationReport(
        project_id="project.golden",
        task_id="task.golden",
        snapshot_id="snapshot.golden",
        task_input_sha256="1" * 64,
        plan=plan,
        results=(
            ArtifactCriterionResult(
                expectation=expectation, actual_sha256=digest, actual_byte_count=6
            ),
        ),
        evaluated_at=datetime(2026, 3, 1, 12, 2, tzinfo=UTC),
    )


GOLDEN_BYTES = (
    b'{"evaluated_at":"2026-03-01T12:02:00Z","evaluator_id":"fixture-artifact-evaluator","eval'
    b'uator_version":1,"plan":{"expectations":[{"criterion_index":0,"expected_byte_count":6,"e'
    b'xpected_sha256":"dd56de4137951d9c92681b03416ec15f886b4482a27e3a517d32f085244cbe5d","refe'
    b'rence":{"artifact_id":"artifact.golden","schema_version":1,"scope":{"project_id":"projec'
    b't.golden","run_id":"run.golden","schema_version":1,"task_id":"task.golden"}},"schema_ver'
    b'sion":1}],"schema_version":1,"task_input_sha256":"11111111111111111111111111111111111111'
    b'11111111111111111111111111","test_only":true},"project_id":"project.golden","results":[{'
    b'"actual_byte_count":6,"actual_sha256":"dd56de4137951d9c92681b03416ec15f886b4482a27e3a517'
    b'd32f085244cbe5d","expectation":{"criterion_index":0,"expected_byte_count":6,"expected_sh'
    b'a256":"dd56de4137951d9c92681b03416ec15f886b4482a27e3a517d32f085244cbe5d","reference":{"a'
    b'rtifact_id":"artifact.golden","schema_version":1,"scope":{"project_id":"project.golden",'
    b'"run_id":"run.golden","schema_version":1,"task_id":"task.golden"}},"schema_version":1},"'
    b'schema_version":1}],"schema_version":1,"snapshot_id":"snapshot.golden","task_id":"task.g'
    b'olden","task_input_sha256":"111111111111111111111111111111111111111111111111111111111111'
    b'1111"}'
)


def test_report_encoding_is_deterministic_pinned_and_round_trips() -> None:
    report = golden_report()
    encoded = encode_evaluation_report(report)
    assert encoded == encode_evaluation_report(report)
    assert encoded == GOLDEN_BYTES
    assert decode_evaluation_report(encoded) == report
    assert encoded.isascii()
    parsed = json.loads(encoded)
    assert set(parsed) == {
        "schema_version",
        "evaluator_id",
        "evaluator_version",
        "project_id",
        "task_id",
        "snapshot_id",
        "task_input_sha256",
        "plan",
        "results",
        "evaluated_at",
    }
    assert b" " not in encoded and b"\n" not in encoded
    with pytest.raises(TypeError):
        encode_evaluation_report(cast(Any, {"report": 1}))


def _decode_cases() -> dict[str, bytes]:
    good = encode_evaluation_report(golden_report())
    text = good.decode("ascii")
    parsed = json.loads(text)
    return {
        "empty": b"",
        "not utf-8": b"\xff\xfe",
        "bom": b"\xef\xbb\xbf" + good,
        "trailing newline": good + b"\n",
        "pretty": json.dumps(parsed, indent=2, sort_keys=True).encode("ascii"),
        "unsorted": json.dumps(dict(reversed(parsed.items())), separators=(",", ":")).encode(
            "ascii"
        ),
        "escaped but equal": text.replace("project.golden", "project\\u002egolden").encode(),
        "duplicate key": text.replace(
            '{"evaluated_at"', '{"evaluated_at":"x","evaluated_at"', 1
        ).encode("ascii"),
        "nan": text.replace('"evaluator_version":1', '"evaluator_version":NaN').encode("ascii"),
        "unknown field": text.replace("{", '{"extra":1,', 1).encode("ascii"),
        "wrong version": text.replace('"evaluator_version":1', '"evaluator_version":2').encode(),
        "not an object": b"[]",
        "deep nesting": b"[" * 100_000 + b"]" * 100_000,
        "over the bound": b" " * (1_048_576 + 1),
    }


@pytest.mark.parametrize("name", tuple(_decode_cases()))
def test_report_decoding_rejects_non_canonical_and_invalid_content(name: str) -> None:
    with pytest.raises(ValueError):
        decode_evaluation_report(_decode_cases()[name])


def test_report_decoding_rejects_non_bytes() -> None:
    with pytest.raises(TypeError):
        decode_evaluation_report(cast(Any, encode_evaluation_report(golden_report()).decode()))


def test_report_end_to_end_publishes_validation_artifact_without_state_change(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    assert report.passed is True
    before = head_task(env)

    publication = publish_report(env, report)

    assert publication.category == "VALIDATION"
    assert publication.record.media_type == "application/json"
    assert publication.record.scope == env.scope
    assert publication.record.created_at == REPORT_AT
    content = read_verified_artifact(publication.reference, env.execution_store, env.content_store)
    assert content == encode_evaluation_report(report)
    assert decode_evaluation_report(content) == report
    task = head_task(env)
    assert task.task.state == before.task.state == "RUNNING"
    assert task.task.finished_at is None
    assert task.task.result_artifact_refs == before.task.result_artifact_refs
    assert task.task.validation_artifact_refs == (publication.reference,)
    assert task.current_run == env.scope
    assert task.task.updated_at == REPORT_AT
    receipt = env.task_store.get_task_revision(env.key, task.storage_revision)
    assert receipt is not None and receipt.reason == "Validation artifact reference published."
    bundle = head_bundle(env).bundle
    assert [item.artifact_id for item in bundle.artifacts] == ["artifact.result", "artifact.report"]
    assert bundle.run.state == "PENDING"
    assert bundle.run.finished_at is None

    snapshot = fingerprint(env)
    assert publish_report(env, report) == publication
    assert fingerprint(env) == snapshot


def test_report_publication_requires_the_exact_fixture_opt_in_before_any_store_call() -> None:
    explode = cast(Any, ExplodingStore())
    report = golden_report()
    for value in (False, 1, "yes", None):
        with pytest.raises(EvaluationValidationError):
            publish_evaluation_report(
                report,
                artifact_id="artifact.report",
                created_at=REPORT_AT,
                task_key=TaskKey(project_id="project.golden", task_id="task.golden"),
                task_store=explode,
                execution_store=explode,
                content_store=explode,
                invocation_history=explode,
                fixture_test_only=cast(Any, value),
            )
    with pytest.raises(EvaluationValidationError):
        publish_evaluation_report(
            report,
            artifact_id="artifact.report",
            created_at=REPORT_AT,
            task_key=TaskKey(project_id="project.golden", task_id="task.golden"),
            task_store=explode,
            execution_store=explode,
            content_store=explode,
            invocation_history=explode,
        )


def _tamper(report: TaskEvaluationReport, **changes: Any) -> TaskEvaluationReport:
    data = report.model_dump(mode="json")
    data.update(changes)
    return TaskEvaluationReport.model_validate(data)


def test_report_pin_mismatches_and_fabricated_reports_write_nothing(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    snapshot = fingerprint(env)

    other_digest = "9" * 64
    other_plan = report.plan.model_dump(mode="json") | {"task_input_sha256": other_digest}
    fabricated_results = report.model_dump(mode="json")["results"]
    fabricated_results[0]["actual_sha256"] = "f" * 64
    fabricated_results[0]["actual_byte_count"] = 1
    wrong_expectation = report.plan.model_dump(mode="json")
    wrong_expectation["expectations"][0]["expected_sha256"] = "e" * 64
    wrong_results = report.model_dump(mode="json")["results"]
    wrong_results[0]["expectation"]["expected_sha256"] = "e" * 64

    variants = {
        "other snapshot": _tamper(report, snapshot_id="snapshot.other"),
        "input digest mismatch": _tamper(report, task_input_sha256=other_digest, plan=other_plan),
        "fabricated actual facts": _tamper(report, results=fabricated_results),
        "plan differs from the Task pin": _tamper(
            report, plan=wrong_expectation, results=wrong_results
        ),
    }
    for name, variant in variants.items():
        with pytest.raises(ArtifactPublicationIneligible):
            publish_report(env, variant)
        assert fingerprint(env) == snapshot, name

    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report, created_at=EVALUATED_AT - timedelta(seconds=1))
    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report, clock=early_clock)
    assert fingerprint(env) == snapshot


def test_report_is_ineligible_while_waiting_and_allowed_while_recovering(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    transition_task(env, "WAITING_FOR_QUOTA")
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report)
    assert fingerprint(env) == snapshot
    transition_task(env, "RECOVERING")
    assert publish_report(env, report).category == "VALIDATION"
    assert head_task(env).task.state == "RECOVERING"


def test_report_without_task_pin_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path, pin=False)
    publish(env)
    report = make_report(env)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report)
    assert fingerprint(env) == snapshot


def test_report_published_before_a_later_result_becomes_stale(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    second_bytes = b"later result"
    second = make_record(
        env.scope, "artifact.later", second_bytes, EVALUATED_AT - timedelta(seconds=10)
    )
    publish(env, second, second_bytes)
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report)
    assert fingerprint(env) == snapshot


def test_completed_report_publication_is_a_verified_noop_after_a_later_task_transition(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    first = publish_report(env, report)
    transition_task(env, "WAITING_FOR_APPROVAL")
    snapshot = fingerprint(env)

    again = publish_report(env, report)

    assert again.reference == first.reference
    assert again.record == first.record
    assert again.run_storage_revision == first.run_storage_revision
    assert again.task_storage_revision == first.task_storage_revision + 1
    assert fingerprint(env) == snapshot


def test_report_run_write_without_task_reference_completes_after_the_task_resumes(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    # Task reads: 1 selects the Run, 2 is the eligibility check, 3 is the CAS base.
    racy = RacyTaskStore(env.task_store, {3: lambda: transition_task(env, "WAITING_FOR_QUOTA")})
    with pytest.raises(ArtifactPublicationConflict):
        publish_report(env, report, task_store=racy)
    # The Run history holds the report artifact but the Task cannot declare it while WAITING.
    assert [item.artifact_id for item in head_bundle(env).bundle.artifacts] == [
        "artifact.result",
        "artifact.report",
    ]
    assert head_task(env).task.validation_artifact_refs == ()
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish_report(env, report)
    assert fingerprint(env) == snapshot
    transition_task(env, "RUNNING")
    assert publish_report(env, report).category == "VALIDATION"
    assert len(head_bundle(env).bundle.artifacts) == 2
    assert len(head_task(env).task.validation_artifact_refs) == 1


# ---------------------------------------------------------------------------
# Integration with the offline bridge
# ---------------------------------------------------------------------------


def test_bridge_result_report_and_replay_is_a_noop_without_adapter_or_run_write(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, attempts=True, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True)
    first = asyncio.run(env.driver.run(env.plan, adapter, authorizer=allow_action))
    assert first.status == "RECEIVED"
    assert adapter.effect_calls == 1

    result = publish(env)
    report = make_report(env)
    validation = publish_report(env, report)

    task = head_task(env)
    assert task.task.state == "RUNNING"
    assert task.task.finished_at is None
    assert task.task.result_artifact_refs == (result.reference,)
    assert task.task.validation_artifact_refs == (validation.reference,)
    bundle = head_bundle(env)
    assert bundle.bundle.run.state == "PENDING"
    assert bundle.bundle.run.checkpoint_ref == first.checkpoint_ref
    assert bundle.storage_revision == 4
    assert [item.artifact_id for item in bundle.bundle.artifacts] == [
        "artifact.result",
        "artifact.report",
    ]
    assert report.passed is True
    assert decode_evaluation_report(
        read_verified_artifact(validation.reference, env.execution_store, env.content_store)
    ) == (report)

    counting = FakeProviderAdapter(fixture_test_only=True)
    runs_before = fingerprint(env)["execution"]
    replay = asyncio.run(env.driver.run(env.plan, counting, authorizer=allow_action))
    assert replay.status == "RECEIVED"
    assert replay.checkpoint_ref == first.checkpoint_ref
    assert replay.projection_committed_at is None
    assert replay.storage_revision == bundle.storage_revision
    assert counting.effect_calls == 0
    assert fingerprint(env)["execution"] == runs_before


def test_publication_never_calls_a_provider_or_changes_attempt_facts(tmp_path: Path) -> None:
    env = make_env(tmp_path, attempts=True)
    set_checkpoint(env)
    register_invocation(env, "RECEIVED")
    before = head_bundle(env).bundle
    publish(env)
    after = head_bundle(env).bundle
    for field in ("steps", "attempts", "actions", "approvals", "snapshot"):
        assert getattr(after, field) == getattr(before, field)
    assert after.run.state == before.run.state
    assert after.run.checkpoint_ref == before.run.checkpoint_ref
    assert head_task(env).task.state == "RUNNING"


# ---------------------------------------------------------------------------
# Child-process crash and concurrency evidence
# ---------------------------------------------------------------------------


def _write_inputs(
    env: Env, name: str, record: ArtifactRecord, content: bytes, *, report: Any = None
) -> None:
    inputs = env.root / "inputs"
    inputs.mkdir(exist_ok=True)
    (inputs / "task-key.json").write_text(env.key.model_dump_json(), encoding="ascii")
    (inputs / f"{name}.record.json").write_text(record.model_dump_json(), encoding="ascii")
    (inputs / f"{name}.content.bin").write_bytes(content)
    if report is not None:
        (inputs / "report.json").write_text(report.model_dump_json(), encoding="ascii")
        (inputs / "report-args.json").write_text(
            json.dumps(
                {"artifact_id": record.artifact_id, "created_at": record.created_at.isoformat()}
            ),
            encoding="ascii",
        )


def _worker_env() -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def _child(env: Env, stage: str, kind: str, name: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WORKER), str(env.root), stage, kind, name],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=_worker_env(),
    )


_CRASH_EXPECTATIONS = {
    # stage: (content saved, artifact in Run history, reference in Task)
    "content_before": (False, False, False),
    "content_after": (True, False, False),
    "run_before": (True, False, False),
    "run_after": (True, True, False),
    "task_before": (True, True, False),
    "task_after": (True, True, True),
}


@pytest.mark.parametrize("stage", tuple(_CRASH_EXPECTATIONS))
def test_result_publication_survives_process_exit_at_each_commit(
    tmp_path: Path, stage: str
) -> None:
    env = make_env(tmp_path)
    record = env.record
    _write_inputs(env, "primary", record, RESULT_BYTES)
    base_run = head_bundle(env).storage_revision
    base_task = head_task(env).storage_revision

    crashed = _child(env, stage, "result", "primary")
    assert crashed.returncode == (70 if stage.endswith("_before") else 71), crashed.stderr

    saved, in_run, in_task = _CRASH_EXPECTATIONS[stage]
    assert (env.content_store.read_artifact(record) is not None) is saved
    assert (len(head_bundle(env).bundle.artifacts) == 1) is in_run
    assert (len(head_task(env).task.result_artifact_refs) == 1) is in_task

    recovered = _child(env, "recover", "result", "primary")
    assert recovered.returncode == 0, recovered.stderr
    assert recovered.stdout.startswith("OK")
    assert head_bundle(env).bundle.artifacts == (record,)
    assert head_bundle(env).storage_revision == base_run + 1
    assert head_task(env).task.result_artifact_refs == (env.reference,)
    assert head_task(env).storage_revision == base_task + 1
    assert read_verified_artifact(env.reference, env.execution_store, env.content_store) == (
        RESULT_BYTES
    )

    snapshot = fingerprint(env)
    assert publish(env).run_storage_revision == base_run + 1
    assert fingerprint(env) == snapshot


@pytest.mark.parametrize("stage", ("content_after", "run_after", "task_before", "task_after"))
def test_report_publication_survives_process_exit_at_each_commit(
    tmp_path: Path, stage: str
) -> None:
    env = make_env(tmp_path)
    publish(env)
    report = make_report(env)
    encoded = encode_evaluation_report(report)
    record = make_record(
        env.scope, "artifact.report", encoded, REPORT_AT, media_type="application/json"
    )
    _write_inputs(env, "report", record, encoded, report=report)
    base_run = head_bundle(env).storage_revision
    base_task = head_task(env).storage_revision

    crashed = _child(env, stage, "report", "report")
    assert crashed.returncode == (70 if stage.endswith("_before") else 71), crashed.stderr
    recovered = _child(env, "recover", "report", "report")
    assert recovered.returncode == 0, recovered.stderr

    assert [item.artifact_id for item in head_bundle(env).bundle.artifacts] == [
        "artifact.result",
        "artifact.report",
    ]
    assert head_bundle(env).bundle.artifacts[1] == record
    assert head_bundle(env).storage_revision == base_run + 1
    assert head_task(env).task.validation_artifact_refs == (
        ArtifactReference(artifact_id="artifact.report", scope=env.scope),
    )
    assert head_task(env).storage_revision == base_task + 1
    assert head_task(env).task.state == "RUNNING"


def test_two_processes_publishing_the_same_artifact_leave_one_record_and_reference(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    _write_inputs(env, "primary", env.record, RESULT_BYTES)
    base_run = head_bundle(env).storage_revision
    base_task = head_task(env).storage_revision
    children = [
        subprocess.Popen(
            [sys.executable, str(WORKER), str(env.root), "sync", "result", "primary"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_worker_env(),
        )
        for _ in range(2)
    ]
    outputs = [child.communicate(timeout=90) for child in children]
    codes = sorted(child.returncode for child in children)
    assert all(code in {0, 3} for code in codes), outputs
    assert codes[0] == 0, outputs

    publish(env)
    assert head_bundle(env).bundle.artifacts == (env.record,)
    assert head_bundle(env).storage_revision == base_run + 1
    assert head_task(env).task.result_artifact_refs == (env.reference,)
    assert head_task(env).storage_revision == base_task + 1


def test_two_processes_publishing_different_artifacts_lose_one_cas_then_complete(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    first = env.record
    second_bytes = b"second artifact"
    second = make_record(env.scope, "artifact.second", second_bytes, RESULT_AT)
    _write_inputs(env, "first", first, RESULT_BYTES)
    _write_inputs(env, "second", second, second_bytes)
    children = [
        subprocess.Popen(
            [sys.executable, str(WORKER), str(env.root), "sync", "result", name],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_worker_env(),
        )
        for name in ("first", "second")
    ]
    outputs = [child.communicate(timeout=90) for child in children]
    assert sorted(child.returncode for child in children) == [0, 3], outputs

    publish(env, first)
    publish(env, second, second_bytes)
    artifacts = head_bundle(env).bundle.artifacts
    assert sorted(item.artifact_id for item in artifacts) == ["artifact.result", "artifact.second"]
    references = head_task(env).task.result_artifact_refs
    assert len(references) == len(set(references)) == 2
    assert {item.artifact_id for item in references} == {"artifact.result", "artifact.second"}
    assert head_bundle(env).storage_revision == 3
    assert head_task(env).storage_revision == 4
    for item in artifacts:
        reference = ArtifactReference(artifact_id=item.artifact_id, scope=env.scope)
        assert read_verified_artifact(reference, env.execution_store, env.content_store)


def test_error_hierarchy_is_portable() -> None:
    assert issubclass(ArtifactPublicationIneligible, ArtifactPublicationError)
    assert issubclass(ArtifactPublicationConflict, ArtifactPublicationError)
    assert not issubclass(ArtifactPublicationIneligible, ArtifactPublicationConflict)
