from __future__ import annotations

import asyncio
import hashlib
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
    ProviderExecutionResult,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.core import (
    ArtifactExpectation,
    ArtifactPublicationIneligible,
    FixtureEvaluationPlan,
    OfflineRunDriver,
    RunProjectionConflict,
    RunProjectionError,
    RunProjectionInconsistentEvidence,
    RunProjectionIneligible,
    RunTerminalProjection,
    TaskEvaluationReport,
    evaluate_fixture_task,
    project_terminal_run,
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
    ExecutionStoreConflict,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    StorageCorruptionError,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskWriteReceipt,
    TaskWriteRequest,
    artifact_locator,
)

BASE = datetime(2026, 3, 1, 12, tzinfo=UTC)
RUN_CREATED = BASE - timedelta(seconds=150)
TASK_CREATED = BASE - timedelta(minutes=3)
T_START = BASE + timedelta(seconds=30)
T_ACTION_START = BASE + timedelta(seconds=35)
T_ACTION_END = BASE + timedelta(seconds=36)
T_FINISH = BASE + timedelta(seconds=40)
T_OBSERVED = BASE + timedelta(seconds=41)
RESULT_AT = BASE + timedelta(minutes=1)
EVALUATED_AT = BASE + timedelta(minutes=2)
REPORT_AT = BASE + timedelta(minutes=3)
RESULT_BYTES = b"result bytes for the fixture task\n"
WORKER = Path(__file__).resolve().parent.parent / "run_projection_crash_worker.py"
_RAW_CONNECT = sqlite3.connect


def fixed_clock() -> datetime:
    return BASE + timedelta(days=1)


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

    def project_args(self, **overrides: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "execution_store": self.execution_store,
            "invocation_history": self.invocation_store,
            "task_store": self.task_store,
        }
        arguments.update(overrides)
        return arguments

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
        name="Projection fixture",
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
        "goal": "Project the terminal Run of fixture bytes.",
        "constraints": ("No external effects.",),
        "acceptance_criteria": ("Result bytes match the fixture.",),
        "state": "PENDING",
        "created_at": TASK_CREATED,
        "updated_at": TASK_CREATED,
    }
    values.update(changes)
    return TaskRecord.model_validate(values)


def make_plan(config: ConfigurationSnapshot, scope: RunScope) -> ProviderInvocationPlan:
    intent = ActionIntent(
        action_id="action.publish",
        scope=scope,
        step_id="step.publish",
        attempt_id="attempt.publish",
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
        step_id="step.publish",
        attempt_id="attempt.publish",
        agent_id="agent.publish",
        profile_id="profile.publish",
        provider=FakeProviderAdapter.identity,
        instructions="Explicit test-only request",
        workspace_ref=config.project.workspace_ref,
        timeout_seconds=30,
        required_capability_ids=("execution.fake_fixture",),
    )
    return ProviderInvocationPlan(request=request, actions=(intent,))


def build_bundle(
    config: ConfigurationSnapshot,
    scope: RunScope,
    *,
    checkpoint: bool,
    running_started: datetime | None = None,
) -> ExecutionBundle:
    """One PENDING Step with one PENDING (or RUNNING) Attempt and one PLANNED Action."""
    stamp = RUN_CREATED if running_started is None else running_started
    journal = make_journal_task(config)
    bundled_task = journal.model_copy(update={"updated_at": stamp})
    run = RunRecord(
        scope=scope,
        snapshot_id=config.snapshot_id,
        state="PENDING",
        created_at=RUN_CREATED,
        updated_at=stamp,
        checkpoint_ref="checkpoint.fixture" if checkpoint else None,
    )
    step = StepRecord(
        step_id="step.publish",
        scope=scope,
        description="Run the fake adapter",
        agent_id="agent.publish",
        state="PENDING",
        created_at=RUN_CREATED,
        updated_at=stamp,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.publish",
        scope=scope,
        step_id=step.step_id,
        agent_id="agent.publish",
        provider_id=FakeProviderAdapter.identity.provider_id,
        profile_id="profile.publish",
        attempt_number=1,
        outcome="PENDING" if running_started is None else "RUNNING",
        created_at=RUN_CREATED,
        updated_at=stamp,
        started_at=running_started,
    )
    plan = make_plan(config, scope)
    return ExecutionBundle(
        snapshot=config,
        task=bundled_task,
        run=run,
        steps=(step,),
        attempts=(attempt,),
        actions=(
            ActionRecord(intent=plan.actions[0], created_at=RUN_CREATED, updated_at=RUN_CREATED),
        ),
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
    checkpoint: bool = True,
    start: bool = True,
    driver: bool = False,
    running_started: datetime | None = None,
) -> Env:
    root = tmp_path / "env"
    root.mkdir(parents=True)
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
            bundle=build_bundle(
                config,
                scope,
                checkpoint=checkpoint and not driver,
                running_started=running_started,
            ),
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
            evaluation_plan_sha256=evaluation_plan.plan_sha256,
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
                evaluation_plan_sha256=evaluation_plan.plan_sha256,
                reason="Start fixture Task.",
                expected_revision=1,
            )
        )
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
        plan=make_plan(config, scope),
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


def project(env: Env, **overrides: Any) -> RunTerminalProjection:
    return project_terminal_run(env.scope, **env.project_args(**overrides))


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


def publish(env: Env, **overrides: Any) -> Any:
    arguments = {**env.stores(), **overrides}
    return publish_result_artifact(env.record, RESULT_BYTES, clock=fixed_clock, **arguments)


def make_report(env: Env) -> TaskEvaluationReport:
    head = head_task(env)
    return evaluate_fixture_task(
        head.task,
        env.evaluation_plan,
        env.execution_store,
        env.content_store,
        evaluated_at=EVALUATED_AT,
        fixture_test_only=True,
    )


# ---------------------------------------------------------------------------
# Hand-built receipts
# ---------------------------------------------------------------------------


def make_result(env: Env, outcome: str = "SUCCEEDED", **changes: Any) -> ProviderExecutionResult:
    values: dict[str, Any] = {
        "request_id": env.plan.request.request_id,
        "scope": env.scope,
        "attempt_id": env.plan.request.attempt_id,
        "outcome": outcome,
        "started_at": T_START,
        "finished_at": T_FINISH,
        "observed_at": T_OBSERVED,
        "process_terminated": True,
        "effects": "NONE",
    }
    values.update(changes)
    return ProviderExecutionResult.model_validate(values)


def make_action(env: Env, outcome: str = "SUCCEEDED", **changes: Any) -> ActionRecord:
    values: dict[str, Any] = {
        "intent": env.plan.actions[0],
        "outcome": outcome,
        "created_at": T_ACTION_START,
        "updated_at": T_ACTION_END,
    }
    if outcome == "SUCCEEDED":
        values["dispatched_at"] = T_ACTION_START
        values["finished_at"] = T_ACTION_END
    elif outcome in {"FAILED", "CANCELLED"}:
        values["finished_at"] = T_ACTION_END
    elif outcome == "DISPATCHED":
        values["dispatched_at"] = T_ACTION_START
    values.update(changes)
    return ActionRecord.model_validate(values)


def make_response(
    env: Env, result: ProviderExecutionResult | None, *actions: ActionRecord
) -> ProviderAdapterResult:
    return ProviderAdapterResult(
        exchange=ProviderEventBatch(request=env.plan.request, result=result), actions=actions
    )


def receive(
    env: Env,
    result: ProviderExecutionResult | None,
    *actions: ActionRecord,
    phase: str = "RECEIVED",
) -> None:
    env.invocation_store.register_invocation(env.plan)
    if phase in {"DISPATCHED", "RECEIVED"}:
        env.invocation_store.mark_dispatched(env.plan.key)
    if phase == "RECEIVED":
        env.invocation_store.record_response(env.plan.key, make_response(env, result, *actions))


def receive_success(env: Env) -> None:
    receive(env, make_result(env, effects="COMPLETE"), make_action(env))


def stored_invocation(env: Env) -> ProviderInvocationRecord:
    record = env.invocation_store.get_invocation_for_attempt(env.scope, "attempt.publish")
    assert record is not None
    return record


# ---------------------------------------------------------------------------
# Doubles
# ---------------------------------------------------------------------------


class ExplodingStore:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"store was called: {name}")


class RacyExecutionStore:
    """Delegating store that runs a hook right after a numbered get_run_bundle returns."""

    def __init__(self, inner: SQLiteExecutionStore, hooks: dict[int, Callable[[], object]]) -> None:
        self.inner = inner
        self.hooks = hooks
        self.gets = 0
        self.writes = 0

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
        self.writes += 1
        return self.inner.write_run_bundle(request)


class StubHistory:
    def __init__(self, record: ProviderInvocationRecord | None) -> None:
        self.record = record

    def get_invocation_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None:
        return self.record


class AdapterCounter:
    """Adapter whose use fails the test; replay must not reach a provider."""

    @property
    def capabilities(self) -> Any:
        raise AssertionError("adapter capabilities were read")

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("adapter was called")


async def allow_action(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="fixture allowed")


async def deny_action(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=False, reason="fixture denied")


# ---------------------------------------------------------------------------
# Mapping oracle
# ---------------------------------------------------------------------------

_STATE = {"SUCCEEDED": "COMPLETED", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}


def assert_non_projected_fields_unchanged(before: ExecutionBundle, after: ExecutionBundle) -> None:
    left = before.model_dump(mode="python")
    right = after.model_dump(mode="python")
    for data in (left, right):
        for field in ("outcome", "started_at", "finished_at", "updated_at"):
            data["attempts"][0].pop(field)
        for action in data["actions"]:
            for field in (
                "outcome",
                "dispatched_at",
                "finished_at",
                "result_artifact_ids",
                "updated_at",
            ):
                action.pop(field)
        for field in ("state", "finished_at", "updated_at"):
            data["steps"][0].pop(field)
            data["run"].pop(field)
        data["task"].pop("updated_at")
    assert left == right


def assert_projected(
    env: Env, before: ExecutionBundle, projection: RunTerminalProjection
) -> ExecutionBundle:
    """Check every projected value against the retained receipt, independent of the module."""
    invocation = stored_invocation(env)
    assert invocation.receipt is not None
    result = invocation.receipt.response.exchange.result
    assert result is not None
    responses = {item.intent.action_id: item for item in invocation.receipt.response.actions}
    stored = head_bundle(env)
    after = stored.bundle
    assert projection.status in {"PROJECTED", "ALREADY_PROJECTED"}
    assert projection.scope == env.scope
    assert projection.run_storage_revision == stored.storage_revision
    assert projection.receipt_fingerprint == invocation.receipt.fingerprint
    assert_non_projected_fields_unchanged(before, after)

    attempt = after.attempts[0]
    assert attempt.outcome == result.outcome
    assert attempt.started_at == result.started_at
    assert attempt.finished_at == result.finished_at
    assert result.finished_at is not None
    action_updates = []
    for old in before.actions:
        new = next(item for item in after.actions if item.intent == old.intent)
        response = responses.get(old.intent.action_id)
        if response is None:
            assert new == old
            continue
        assert new.outcome == response.outcome
        assert new.dispatched_at == response.dispatched_at
        assert new.finished_at == response.finished_at
        assert new.result_artifact_ids == response.result_artifact_ids
        assert new.created_at == old.created_at
        assert new.updated_at == max(old.updated_at, response.updated_at)
        action_updates.append(new.updated_at)
    assert attempt.updated_at == max(
        before.attempts[0].updated_at, result.finished_at, *action_updates
    )

    step = after.steps[0]
    assert step.state == _STATE[result.outcome]
    assert step.finished_at == attempt.finished_at
    assert step.updated_at == max(before.steps[0].updated_at, attempt.updated_at)
    run = after.run
    assert run.state == _STATE[result.outcome] == projection.run_state
    assert run.finished_at == step.finished_at
    assert run.updated_at == max(before.run.updated_at, step.updated_at)
    assert run.checkpoint_ref == before.run.checkpoint_ref
    assert after.task.updated_at == max(before.task.updated_at, run.updated_at)
    assert after.task.state == before.task.state
    assert after.task.finished_at is None
    return after


# ---------------------------------------------------------------------------
# Mapping through the real offline bridge and fake adapter
# ---------------------------------------------------------------------------

_SCENARIOS = (
    ("SUCCESS", allow_action, "COMPLETED", "SUCCEEDED"),
    ("SUCCESS", deny_action, "FAILED", "FAILED"),
    ("CANCELLATION", allow_action, "CANCELLED", "PLANNED"),
    ("AUTHENTICATION", allow_action, "FAILED", "PLANNED"),
    ("VERIFIED_QUOTA", allow_action, "FAILED", "PLANNED"),
    ("TRANSIENT_FAILURE", allow_action, "FAILED", "PLANNED"),
    ("TIMEOUT", allow_action, "FAILED", "PLANNED"),
)


@pytest.mark.parametrize(
    ("scenario", "authorizer", "run_state", "action_outcome"),
    _SCENARIOS,
    ids=[f"{item[0]}-{item[1].__name__}" for item in _SCENARIOS],
)
def test_fake_outcomes_project_exact_values_through_the_bridge(
    tmp_path: Path,
    scenario: Any,
    authorizer: Any,
    run_state: str,
    action_outcome: str,
) -> None:
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True, scenario=scenario)
    observation = asyncio.run(env.driver.run(env.plan, adapter, authorizer=authorizer))
    assert observation.status == "RECEIVED"
    before = head_bundle(env)
    assert before.bundle.run.state == "PENDING"
    assert before.bundle.attempts[0].outcome == "PENDING"

    projection = project(env)

    assert projection.status == "PROJECTED"
    assert projection.run_state == run_state
    assert head_bundle(env).storage_revision == before.storage_revision + 1
    after = assert_projected(env, before.bundle, projection)
    assert after.actions[0].outcome == action_outcome
    assert after.run.finished_at == after.steps[0].finished_at == after.attempts[0].finished_at
    assert head_task(env).task.state == "RUNNING"
    assert head_task(env).task.finished_at is None

    # Exact write: content-addressed ID, one extra revision, replay is a fixed point.
    receipt = env.execution_store.get_run_revision(env.scope, projection.run_storage_revision)
    assert receipt is not None
    assert receipt.write_id.startswith("pr.") and len(receipt.write_id) == 3 + 52
    snapshot = fingerprint(env)
    again = project(env)
    assert again.status == "ALREADY_PROJECTED"
    assert again.run_storage_revision == projection.run_storage_revision
    assert again.run_state == run_state
    assert again.receipt_fingerprint == projection.receipt_fingerprint
    assert fingerprint(env) == snapshot


def test_policy_denied_action_failed_receipt_keeps_denial_facts(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True)
    asyncio.run(env.driver.run(env.plan, adapter, authorizer=deny_action))
    assert adapter.effect_calls == 0
    projection = project(env)
    after = head_bundle(env).bundle
    assert projection.run_state == "FAILED"
    assert after.actions[0].outcome == "FAILED"
    assert after.actions[0].dispatched_at is None
    assert after.actions[0].finished_at is not None
    assert after.attempts[0].outcome == "FAILED"
    assert after.steps[0].state == "FAILED"


# ---------------------------------------------------------------------------
# Mapping with hand-built contract-valid receipts
# ---------------------------------------------------------------------------


def test_success_receipt_maps_literal_values_and_derived_timestamps(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    before = head_bundle(env)
    projection = project(env)
    assert projection == RunTerminalProjection(
        scope=env.scope,
        status="PROJECTED",
        run_state="COMPLETED",
        run_storage_revision=2,
        receipt_fingerprint=stored_invocation(env).receipt.fingerprint,  # type: ignore[union-attr]
    )
    after = head_bundle(env).bundle
    attempt = after.attempts[0]
    assert (attempt.outcome, attempt.started_at, attempt.finished_at) == (
        "SUCCEEDED",
        T_START,
        T_FINISH,
    )
    assert attempt.updated_at == T_FINISH
    action = after.actions[0]
    assert (action.outcome, action.dispatched_at, action.finished_at) == (
        "SUCCEEDED",
        T_ACTION_START,
        T_ACTION_END,
    )
    assert action.created_at == RUN_CREATED
    assert action.updated_at == T_ACTION_END
    assert after.steps[0].state == after.run.state == "COMPLETED"
    assert after.steps[0].finished_at == after.run.finished_at == T_FINISH
    assert after.run.updated_at == after.task.updated_at == T_FINISH
    assert after.task.state == "PENDING"
    assert_projected(env, before.bundle, projection)


def test_action_updated_after_the_result_moves_every_derived_timestamp(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    late = T_OBSERVED + timedelta(seconds=5)
    receive(
        env,
        make_result(env, effects="COMPLETE"),
        make_action(env, updated_at=late),
    )
    before = head_bundle(env)
    projection = project(env)
    after = assert_projected(env, before.bundle, projection)
    assert after.actions[0].updated_at == late
    assert after.attempts[0].updated_at == late
    assert after.steps[0].updated_at == after.run.updated_at == after.task.updated_at == late
    assert after.run.finished_at == T_FINISH


def test_failed_receipt_with_a_succeeded_action_and_partial_effects_projects(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    receive(env, make_result(env, "FAILED", effects="PARTIAL"), make_action(env))
    before = head_bundle(env)
    projection = project(env)
    after = assert_projected(env, before.bundle, projection)
    assert projection.run_state == "FAILED"
    assert after.actions[0].outcome == "SUCCEEDED"


def test_cancelled_receipt_without_a_start_leaves_started_at_empty(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive(env, make_result(env, "CANCELLED", started_at=None))
    before = head_bundle(env)
    projection = project(env)
    after = assert_projected(env, before.bundle, projection)
    assert projection.run_state == "CANCELLED"
    assert after.attempts[0].started_at is None
    assert after.actions[0].outcome == "PLANNED"
    assert after.actions[0] == before.bundle.actions[0]


def test_running_attempt_with_the_same_started_at_projects(tmp_path: Path) -> None:
    env = make_env(tmp_path, running_started=T_START)
    receive_success(env)
    before = head_bundle(env)
    assert before.bundle.attempts[0].outcome == "RUNNING"
    projection = project(env)
    after = assert_projected(env, before.bundle, projection)
    assert after.attempts[0].started_at == T_START


@pytest.mark.parametrize(
    "state", ("RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING")
)
def test_every_projectable_task_state_permits_projection(tmp_path: Path, state: str) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    if state != "RUNNING":
        transition_task(env, state)
    assert project(env).status == "PROJECTED"
    assert head_task(env).task.state == state


# ---------------------------------------------------------------------------
# NEEDS_RECONCILIATION: no write
# ---------------------------------------------------------------------------


def _nr_incomplete(env: Env) -> None:
    receive(env, None)


def _nr_unknown_result(env: Env) -> None:
    receive(
        env,
        make_result(
            env,
            "UNKNOWN",
            finished_at=None,
            effects="UNKNOWN",
            process_terminated=None,
        ),
    )


def _nr_unknown_action(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="NONE"), make_action(env, "UNKNOWN"))


def _nr_dispatched_action(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="PARTIAL"), make_action(env, "DISPATCHED"))


def _nr_planned_action(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="NONE"), make_action(env, "PLANNED"))


def _nr_failed_unknown_effects(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="UNKNOWN"))


def _nr_process_none(env: Env) -> None:
    receive(env, make_result(env, "FAILED", process_terminated=None))


def _nr_process_false(env: Env) -> None:
    receive(env, make_result(env, "FAILED", process_terminated=False))


def _nr_partial_without_succeeded(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="PARTIAL"), make_action(env, "FAILED"))


def _nr_partial_without_actions(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="PARTIAL"))


_NR_CASES: dict[str, Callable[[Env], None]] = {
    "incomplete exchange": _nr_incomplete,
    "unknown result": _nr_unknown_result,
    "unknown action": _nr_unknown_action,
    "dispatched action": _nr_dispatched_action,
    "planned action": _nr_planned_action,
    "failed with unknown effects": _nr_failed_unknown_effects,
    "process_terminated None": _nr_process_none,
    "process_terminated False": _nr_process_false,
    "partial effects without a succeeded action": _nr_partial_without_succeeded,
    "partial effects without actions": _nr_partial_without_actions,
}


@pytest.mark.parametrize("name", tuple(_NR_CASES))
def test_unsettled_receipts_need_reconciliation_and_write_nothing(
    tmp_path: Path, name: str
) -> None:
    env = make_env(tmp_path)
    _NR_CASES[name](env)
    snapshot = fingerprint(env)
    projection = project(env)
    assert projection.status == "NEEDS_RECONCILIATION", name
    assert projection.run_state is None
    assert projection.run_storage_revision == 1
    assert projection.receipt_fingerprint == stored_invocation(env).receipt.fingerprint  # type: ignore[union-attr]
    assert fingerprint(env) == snapshot


def test_fake_unknown_outcome_needs_reconciliation_through_the_bridge(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True, scenario="UNKNOWN_OUTCOME")
    asyncio.run(env.driver.run(env.plan, adapter, authorizer=allow_action))
    snapshot = fingerprint(env)
    projection = project(env)
    assert projection.status == "NEEDS_RECONCILIATION"
    assert projection.run_state is None
    assert fingerprint(env) == snapshot


@pytest.mark.parametrize("checkpoint", (False, True))
def test_dispatched_invocation_needs_reconciliation_before_the_checkpoint_rule(
    tmp_path: Path, checkpoint: bool
) -> None:
    env = make_env(tmp_path, checkpoint=checkpoint)
    receive(env, None, phase="DISPATCHED")
    snapshot = fingerprint(env)
    projection = project(env)
    assert projection.status == "NEEDS_RECONCILIATION"
    assert projection.receipt_fingerprint is None
    assert projection.run_state is None
    assert fingerprint(env) == snapshot


# ---------------------------------------------------------------------------
# Inconsistent evidence: no write
# ---------------------------------------------------------------------------


def _bad_none_with_succeeded(env: Env) -> None:
    receive(env, make_result(env, "FAILED", effects="NONE"), make_action(env))


def _bad_complete_without_action(env: Env) -> None:
    receive(env, make_result(env, effects="COMPLETE"))


def _bad_complete_with_failed_action(env: Env) -> None:
    receive(env, make_result(env, effects="COMPLETE"), make_action(env, "FAILED"))


def _bad_action_before_bundle_created(env: Env) -> None:
    before = RUN_CREATED - timedelta(seconds=1)
    receive(
        env,
        make_result(env, "FAILED", started_at=None, effects="NONE"),
        make_action(
            env,
            "FAILED",
            created_at=RUN_CREATED - timedelta(seconds=2),
            updated_at=before,
            finished_at=before,
        ),
    )


def _bad_action_before_result_start(env: Env) -> None:
    early = T_START - timedelta(seconds=1)
    receive(
        env,
        make_result(env, "FAILED", effects="NONE"),
        make_action(env, "FAILED", created_at=early, updated_at=early, finished_at=early),
    )


def _bad_action_after_observed(env: Env) -> None:
    late = T_OBSERVED + timedelta(seconds=1)
    receive(
        env,
        make_result(env, "FAILED", effects="NONE"),
        make_action(env, "FAILED", updated_at=late, finished_at=late),
    )


def _bad_action_after_result_finished(env: Env) -> None:
    late = T_FINISH + timedelta(milliseconds=500)
    receive(
        env,
        make_result(env, "FAILED", effects="NONE"),
        make_action(env, "FAILED", updated_at=late, finished_at=late),
    )


def _bad_dispatch_after_result_finished(env: Env) -> None:
    late = T_FINISH + timedelta(milliseconds=500)
    receive(
        env,
        make_result(env, "FAILED", effects="PARTIAL"),
        make_action(env, dispatched_at=late, updated_at=late, finished_at=late),
    )


def _bad_result_started_before_attempt(env: Env) -> None:
    early = RUN_CREATED - timedelta(seconds=10)
    receive(env, make_result(env, "FAILED", started_at=early))


def _bad_result_finished_before_attempt(env: Env) -> None:
    early = RUN_CREATED - timedelta(seconds=10)
    receive(env, make_result(env, "FAILED", started_at=None, finished_at=early))


def _bad_cancelled_conflict(env: Env) -> None:
    receive(env, make_result(env, "CANCELLED", effects="COMPLETE"))


_INCONSISTENT_CASES: dict[str, tuple[Callable[[Env], None], dict[str, Any]]] = {
    "none effects with a succeeded action": (_bad_none_with_succeeded, {}),
    "complete effects without the planned action": (_bad_complete_without_action, {}),
    "complete effects with a failed planned action": (_bad_complete_with_failed_action, {}),
    "action before the bundle action was created": (_bad_action_before_bundle_created, {}),
    "action before the result started": (_bad_action_before_result_start, {}),
    "action after the result was observed": (_bad_action_after_observed, {}),
    "action finished after the result finished": (_bad_action_after_result_finished, {}),
    "action dispatched after the result finished": (_bad_dispatch_after_result_finished, {}),
    "result started before the Attempt": (_bad_result_started_before_attempt, {}),
    "result finished before the Attempt": (_bad_result_finished_before_attempt, {}),
    "complete effects on a cancelled result": (_bad_cancelled_conflict, {}),
    "running attempt with another started_at": (
        lambda env: receive_success(env),
        {"running_started": T_START + timedelta(seconds=1)},
    ),
    "running attempt with a result that never started": (
        lambda env: receive(env, make_result(env, "FAILED", started_at=None)),
        {"running_started": T_START},
    ),
}


@pytest.mark.parametrize("name", tuple(_INCONSISTENT_CASES))
def test_inconsistent_evidence_raises_a_typed_error_and_writes_nothing(
    tmp_path: Path, name: str
) -> None:
    prepare, options = _INCONSISTENT_CASES[name]
    env = make_env(tmp_path, **options)
    prepare(env)
    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionInconsistentEvidence):
        project(env)
    assert fingerprint(env) == snapshot, name


def test_response_action_absent_from_the_bundle_is_inconsistent_evidence(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    extra_intent = env.plan.actions[0].model_copy(update={"action_id": "action.extra"})
    plan = ProviderInvocationPlan(
        request=env.plan.request, actions=(env.plan.actions[0], extra_intent)
    )
    extra = make_action(env, "FAILED").model_copy(update={"intent": extra_intent})
    response = ProviderAdapterResult(
        exchange=ProviderEventBatch(
            request=env.plan.request, result=make_result(env, "FAILED", effects="NONE")
        ),
        actions=(ActionRecord.model_validate(extra.model_dump(mode="python")),),
    )
    record = ProviderInvocationRecord(
        plan=plan,
        registered_at=BASE,
        phase="RECEIVED",
        dispatched_at=BASE,
        receipt=ProviderInvocationReceipt(plan=plan, response=response, received_at=T_OBSERVED),
    )
    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionInconsistentEvidence):
        project(env, invocation_history=StubHistory(record))
    assert fingerprint(env) == snapshot


# ---------------------------------------------------------------------------
# Ineligible states: no write
# ---------------------------------------------------------------------------


def _add_second_step(env: Env) -> None:
    def mutate(data: dict[str, Any]) -> None:
        step = dict(data["steps"][0])
        step.update(step_id="step.second", created_at=T_FINISH, updated_at=T_FINISH)
        data["steps"][0].update(state="COMPLETED", updated_at=T_FINISH, finished_at=T_FINISH)
        data["attempts"][0].update(
            outcome="SUCCEEDED", started_at=T_START, updated_at=T_FINISH, finished_at=T_FINISH
        )
        data["steps"] = [*data["steps"], step]
        data["run"]["updated_at"] = T_FINISH
        data["task"]["updated_at"] = T_FINISH

    rewrite_run(env, mutate)


def _add_second_attempt(env: Env) -> None:
    def settle(data: dict[str, Any]) -> None:
        data["steps"][0]["updated_at"] = T_FINISH
        data["attempts"][0].update(
            outcome="SUCCEEDED", started_at=T_START, updated_at=T_FINISH, finished_at=T_FINISH
        )
        data["run"]["updated_at"] = T_FINISH
        data["task"]["updated_at"] = T_FINISH

    def append(data: dict[str, Any]) -> None:
        attempt = dict(data["attempts"][0])
        attempt.update(
            attempt_id="attempt.second",
            attempt_number=2,
            outcome="PENDING",
            created_at=T_FINISH,
            started_at=None,
            finished_at=None,
        )
        data["attempts"] = [*data["attempts"], attempt]

    rewrite_run(env, settle)
    rewrite_run(env, append)


def _undeclared_artifact(env: Env) -> None:
    def mutate(data: dict[str, Any]) -> None:
        data["artifacts"] = [env.record.model_dump(mode="python")]
        data["run"]["updated_at"] = RESULT_AT
        data["task"]["updated_at"] = RESULT_AT

    rewrite_run(env, mutate)


def _unpublished_provider_artifact(env: Env) -> None:
    reference = ArtifactReference(artifact_id="artifact.unpublished", scope=env.scope)
    receive(env, make_result(env, artifacts=(reference,)))


def _unpublished_action_artifact(env: Env) -> None:
    receive(
        env,
        make_result(env, effects="COMPLETE"),
        make_action(env, result_artifact_ids=("artifact.unpublished",)),
    )


def _no_checkpoint(env: Env) -> None:
    def mutate(data: dict[str, Any]) -> None:
        data["run"]["checkpoint_ref"] = None

    rewrite_run(env, mutate)


def _multi_step(env: Env) -> None:
    receive_success(env)
    _add_second_step(env)


def _multi_attempt(env: Env) -> None:
    receive_success(env)
    _add_second_attempt(env)


def _missing_invocation(env: Env) -> None:
    return None


def _planned_invocation(env: Env) -> None:
    receive(env, None, phase="PLANNED")


def _missing_checkpoint(env: Env) -> None:
    receive_success(env)
    _no_checkpoint(env)


def _task_without_run(env: Env) -> None:
    receive_success(env)


def _run_artifact_not_declared(env: Env) -> None:
    receive_success(env)
    _undeclared_artifact(env)


_INELIGIBLE_CASES: dict[str, tuple[Callable[[Env], None], dict[str, Any]]] = {
    "multi step": (_multi_step, {}),
    "multi attempt": (_multi_attempt, {}),
    "no invocation": (_missing_invocation, {}),
    "planned invocation": (_planned_invocation, {}),
    "no checkpoint": (_missing_checkpoint, {}),
    "task has no selected run": (_task_without_run, {"start": False}),
    "run artifact not declared by the task": (_run_artifact_not_declared, {}),
    "unpublished provider artifact": (_unpublished_provider_artifact, {}),
    "unpublished action result artifact": (_unpublished_action_artifact, {}),
}


@pytest.mark.parametrize("name", tuple(_INELIGIBLE_CASES))
def test_ineligible_states_raise_and_write_nothing(tmp_path: Path, name: str) -> None:
    prepare, options = _INELIGIBLE_CASES[name]
    env = make_env(tmp_path, **options)
    prepare(env)
    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionIneligible):
        project(env)
    assert fingerprint(env) == snapshot, name


def test_missing_run_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    snapshot = fingerprint(env)
    other = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.missing")
    with pytest.raises(RunProjectionIneligible):
        project_terminal_run(other, **env.project_args())
    assert fingerprint(env) == snapshot


def test_missing_task_head_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    empty = SQLiteTaskStore(
        env.root / "other-tasks.sqlite",
        SQLiteConfigurationStore(env.root / "other-config.sqlite"),
        env.execution_store,
    )
    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionIneligible):
        project(env, task_store=empty)
    assert fingerprint(env) == snapshot


def test_task_selecting_another_run_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    other = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.other")

    class OtherRunTasks:
        def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
            head = env.task_store.get_task(key)
            assert head is not None
            return head.model_copy(update={"current_run": other})

    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionIneligible):
        project(env, task_store=OtherRunTasks())
    assert fingerprint(env) == snapshot


def test_terminal_states_that_differ_from_the_target_are_inconsistent_evidence(
    tmp_path: Path,
) -> None:
    def run_terminal(data: dict[str, Any]) -> None:
        data["run"].update(state="FAILED", finished_at=T_FINISH, updated_at=T_FINISH)
        data["task"]["updated_at"] = T_FINISH

    def step_terminal(data: dict[str, Any]) -> None:
        data["steps"][0].update(state="FAILED", finished_at=T_FINISH, updated_at=T_FINISH)
        data["run"]["updated_at"] = T_FINISH
        data["task"]["updated_at"] = T_FINISH

    def attempt_terminal(data: dict[str, Any]) -> None:
        data["attempts"][0].update(outcome="FAILED", finished_at=T_FINISH, updated_at=T_FINISH)
        data["steps"][0]["updated_at"] = T_FINISH
        data["run"]["updated_at"] = T_FINISH
        data["task"]["updated_at"] = T_FINISH

    def wrong_terminal(data: dict[str, Any]) -> None:
        # Fully projected as FAILED although the receipt says SUCCEEDED.
        attempt_terminal(data)
        data["steps"][0].update(state="FAILED", finished_at=T_FINISH)
        data["run"].update(state="FAILED", finished_at=T_FINISH)

    for index, mutate in enumerate((run_terminal, step_terminal, attempt_terminal, wrong_terminal)):
        env = make_env(tmp_path / f"case{index}")
        receive_success(env)
        rewrite_run(env, mutate)
        snapshot = fingerprint(env)
        with pytest.raises(RunProjectionInconsistentEvidence):
            project(env)
        assert fingerprint(env) == snapshot, mutate.__name__


def test_invalid_scope_is_rejected_before_any_store_call() -> None:
    explode = cast(Any, ExplodingStore())
    with pytest.raises(TypeError):
        project_terminal_run(
            cast(Any, "not a scope"),
            execution_store=explode,
            invocation_history=explode,
            task_store=explode,
        )
    bad = RunScope.model_construct(project_id="Bad Id", task_id="task.publish", run_id="run.x")
    with pytest.raises(ValueError):
        project_terminal_run(
            bad, execution_store=explode, invocation_history=explode, task_store=explode
        )


def test_mismatched_invocation_history_is_storage_corruption(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    other_plan = make_plan(env.config, env.scope)
    request = other_plan.request.model_copy(update={"attempt_id": "attempt.other"})
    record = ProviderInvocationRecord(
        plan=ProviderInvocationPlan(request=request), registered_at=BASE
    )
    with pytest.raises(StorageCorruptionError):
        project(env, invocation_history=StubHistory(record))


def test_projection_model_and_error_hierarchy_are_portable(tmp_path: Path) -> None:
    for error in (
        RunProjectionIneligible,
        RunProjectionInconsistentEvidence,
        RunProjectionConflict,
    ):
        assert issubclass(error, RunProjectionError)
    assert not issubclass(RunProjectionIneligible, RunProjectionInconsistentEvidence)
    assert not issubclass(RunProjectionInconsistentEvidence, RunProjectionIneligible)
    scope = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.publish")
    with pytest.raises(ValidationError):
        RunTerminalProjection(scope=scope, status="PROJECTED", run_storage_revision=2)
    with pytest.raises(ValidationError):
        RunTerminalProjection(
            scope=scope,
            status="NEEDS_RECONCILIATION",
            run_state="FAILED",
            run_storage_revision=2,
        )
    with pytest.raises(ValidationError):
        RunTerminalProjection(
            scope=scope,
            status="PROJECTED",
            run_state="RUNNING",
            run_storage_revision=2,
            receipt_fingerprint="0" * 64,
        )
    value = RunTerminalProjection(
        scope=scope,
        status="PROJECTED",
        run_state="FAILED",
        run_storage_revision=2,
        receipt_fingerprint="0" * 64,
    )
    assert RunTerminalProjection.model_validate_json(value.model_dump_json()) == value


# ---------------------------------------------------------------------------
# Idempotency and in-process races
# ---------------------------------------------------------------------------


def test_exact_reinvocation_is_a_noop_even_after_the_task_head_moves(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    first = project(env)
    assert first.status == "PROJECTED"
    snapshot = fingerprint(env)
    assert project(env).status == "ALREADY_PROJECTED"
    transition_task(env, "WAITING_FOR_QUOTA")
    snapshot = fingerprint(env)
    again = project(env)
    assert again.status == "ALREADY_PROJECTED"
    assert again.run_state == "COMPLETED"
    assert again.run_storage_revision == first.run_storage_revision
    assert fingerprint(env) == snapshot
    # An ineligible Task head does not matter for the fixed point either.
    assert project(env, task_store=ExplodingStore()).status == "ALREADY_PROJECTED"


def test_dispatched_ordering_wins_over_the_missing_checkpoint(tmp_path: Path) -> None:
    env = make_env(tmp_path, checkpoint=False)
    receive(env, None, phase="DISPATCHED")
    assert project(env).status == "NEEDS_RECONCILIATION"
    env2 = make_env(tmp_path / "second", checkpoint=False)
    receive(env2, make_result(env2, effects="NONE"))
    with pytest.raises(RunProjectionIneligible):
        project(env2)


def test_publisher_run_write_after_the_check_loses_the_cas_then_recovers(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)

    def publisher_run_write_only() -> None:
        def mutate(data: dict[str, Any]) -> None:
            data["artifacts"] = [env.record.model_dump(mode="python")]
            data["run"]["updated_at"] = RESULT_AT
            data["task"]["updated_at"] = RESULT_AT

        rewrite_run(env, mutate)

    racy = RacyExecutionStore(env.execution_store, {2: publisher_run_write_only})
    with pytest.raises(RunProjectionConflict) as raised:
        project(env, execution_store=racy)
    assert isinstance(raised.value.__cause__, ExecutionStoreConflict)
    assert head_bundle(env).storage_revision == 2
    assert head_bundle(env).bundle.run.state == "PENDING"

    # The publisher's Run commit has no Task reference yet: projection stays closed.
    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionIneligible):
        project(env)
    assert fingerprint(env) == snapshot

    publication = publish(env)
    assert publication.category == "RESULT"
    projection = project(env)
    assert projection.status == "PROJECTED"
    assert head_bundle(env).bundle.artifacts == (env.record,)
    assert head_task(env).task.result_artifact_refs == (env.reference,)


def test_full_publication_between_the_checks_is_seen_by_the_recheck(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    racy = RacyExecutionStore(env.execution_store, {1: lambda: publish(env)})
    projection = project(env, execution_store=racy)
    assert projection.status == "PROJECTED"
    assert racy.writes == 1
    assert head_bundle(env).bundle.artifacts == (env.record,)
    assert head_bundle(env).bundle.run.state == "COMPLETED"


def test_publisher_after_the_projection_is_refused_as_terminal(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    assert project(env).status == "PROJECTED"
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env)
    assert fingerprint(env) == snapshot


def test_projection_between_a_publishers_check_and_run_write_refuses_the_publisher(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    racy = RacyExecutionStore(env.execution_store, {1: lambda: project(env)})
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env, execution_store=racy)
    assert head_bundle(env).bundle.run.state == "COMPLETED"
    assert head_bundle(env).bundle.artifacts == ()
    assert head_task(env).task.result_artifact_refs == ()


def test_two_in_process_projectors_with_one_base_replay_the_same_write(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    seen: list[RunTerminalProjection] = []
    racy = RacyExecutionStore(env.execution_store, {2: lambda: seen.append(project(env))})
    outer = project(env, execution_store=racy)
    # The inner projector committed first; the outer one still holds the same base, builds the
    # identical content-addressed write ID and gets the original receipt back.
    assert seen[0].status == outer.status == "PROJECTED"
    assert seen[0].run_storage_revision == outer.run_storage_revision == 2
    assert racy.writes == 1
    assert head_bundle(env).storage_revision == 2
    assert project(env).status == "ALREADY_PROJECTED"


# ---------------------------------------------------------------------------
# Integration: bridge, publication, evaluation, report, projection
# ---------------------------------------------------------------------------


def test_bridge_publication_evaluation_report_projection_and_replay(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True)
    first = asyncio.run(env.driver.run(env.plan, adapter, authorizer=allow_action))
    assert first.status == "RECEIVED"
    assert adapter.effect_calls == 1

    result = publish(env)
    report = make_report(env)
    assert report.passed is True
    validation = publish_evaluation_report(
        report,
        artifact_id="artifact.report",
        created_at=REPORT_AT,
        fixture_test_only=True,
        clock=fixed_clock,
        **env.stores(),
    )
    before = head_bundle(env)
    task_before = head_task(env)
    assert before.bundle.run.state == "PENDING"

    projection = project(env)

    assert projection.status == "PROJECTED"
    assert projection.run_state == "COMPLETED"
    after = assert_projected(env, before.bundle, projection)
    assert after.artifacts == before.bundle.artifacts
    assert [item.artifact_id for item in after.artifacts] == ["artifact.result", "artifact.report"]

    # The Task stays RUNNING and its journal is untouched.
    task_after = head_task(env)
    assert task_after == task_before
    assert task_after.task.state == "RUNNING"
    assert task_after.task.finished_at is None
    assert task_after.task.result_artifact_refs == (result.reference,)
    assert task_after.task.validation_artifact_refs == (validation.reference,)
    for revision in range(1, task_after.storage_revision + 1):
        receipt = env.task_store.get_task_revision(env.key, revision)
        assert receipt is not None and receipt.stored.storage_revision == revision
    replayed = env.task_store.write_task(_original_running_request(env))
    assert replayed.stored.storage_revision == 2

    # Evaluation still passes on the terminal Run (the report's own time is now in the past).
    again = evaluate_fixture_task(
        task_after.task,
        env.evaluation_plan,
        env.execution_store,
        env.content_store,
        evaluated_at=REPORT_AT,
        fixture_test_only=True,
    )
    assert again.passed is True
    assert again.plan_sha256 == report.plan_sha256
    assert again.task_input_sha256 == report.task_input_sha256

    # Driver replay: zero adapter calls and no Run write.
    snapshot = fingerprint(env)
    replay = asyncio.run(env.driver.run(env.plan, cast(Any, AdapterCounter())))
    assert replay.status == "RECEIVED"
    assert replay.projection_committed_at is None
    assert replay.checkpoint_ref == first.checkpoint_ref
    assert replay.storage_revision == projection.run_storage_revision
    assert fingerprint(env) == snapshot
    assert project(env).status == "ALREADY_PROJECTED"
    assert fingerprint(env) == snapshot


def _original_running_request(env: Env) -> TaskWriteRequest:
    pending = make_journal_task(env.config)
    return TaskWriteRequest(
        write_id="task.running",
        task=pending.model_copy(update={"state": "RUNNING", "updated_at": BASE}),
        current_run=env.scope,
        evaluation_plan_sha256=env.evaluation_plan.plan_sha256,
        reason="Start fixture Task.",
        expected_revision=1,
    )


# ---------------------------------------------------------------------------
# Child-process crash and concurrency evidence
# ---------------------------------------------------------------------------


def _write_inputs(env: Env, name: str, record: ArtifactRecord, content: bytes) -> None:
    inputs = env.root / "inputs"
    inputs.mkdir(exist_ok=True)
    (inputs / "task-key.json").write_text(env.key.model_dump_json(), encoding="ascii")
    (inputs / "scope.json").write_text(env.scope.model_dump_json(), encoding="ascii")
    (inputs / f"{name}.record.json").write_text(record.model_dump_json(), encoding="ascii")
    (inputs / f"{name}.content.bin").write_bytes(content)


def _worker_env() -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def _child(
    env: Env, stage: str, kind: str, name: str = "primary"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WORKER), str(env.root), stage, kind, name],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=_worker_env(),
    )


def _prepared(tmp_path: Path) -> Env:
    env = make_env(tmp_path)
    receive_success(env)
    _write_inputs(env, "primary", env.record, RESULT_BYTES)
    return env


@pytest.mark.parametrize("stage", ("run_before", "run_after"))
def test_projection_survives_process_exit_around_the_run_commit(tmp_path: Path, stage: str) -> None:
    env = _prepared(tmp_path)
    base = head_bundle(env).storage_revision

    crashed = _child(env, stage, "project")
    assert crashed.returncode == (70 if stage.endswith("_before") else 71), crashed.stderr
    committed = stage == "run_after"
    assert (head_bundle(env).bundle.run.state == "COMPLETED") is committed
    assert head_bundle(env).storage_revision == base + (1 if committed else 0)

    recovered = _child(env, "plain", "project")
    assert recovered.returncode == 0, recovered.stderr
    status = "ALREADY_PROJECTED" if committed else "PROJECTED"
    assert recovered.stdout.strip() == f"OK {status} {base + 1}"
    assert head_bundle(env).storage_revision == base + 1
    assert head_bundle(env).bundle.run.state == "COMPLETED"
    assert head_bundle(env).bundle.attempts[0].outcome == "SUCCEEDED"
    assert project(env).status == "ALREADY_PROJECTED"
    assert head_task(env).task.state == "RUNNING"


def test_publisher_exit_after_its_run_commit_blocks_projection_until_reinvoked(
    tmp_path: Path,
) -> None:
    env = _prepared(tmp_path)
    base_run = head_bundle(env).storage_revision
    base_task = head_task(env).storage_revision

    crashed = _child(env, "run_after", "publish")
    assert crashed.returncode == 71, crashed.stderr
    assert head_bundle(env).bundle.artifacts == (env.record,)
    assert head_task(env).task.result_artifact_refs == ()

    snapshot = fingerprint(env)
    with pytest.raises(RunProjectionIneligible):
        project(env)
    blocked = _child(env, "plain", "project")
    assert blocked.returncode == 4 and blocked.stdout.strip() == "INELIGIBLE", blocked.stderr
    assert fingerprint(env) == snapshot

    recovered = _child(env, "plain", "publish")
    assert recovered.returncode == 0, recovered.stderr
    assert head_task(env).task.result_artifact_refs == (env.reference,)
    assert head_task(env).storage_revision == base_task + 1
    assert head_bundle(env).storage_revision == base_run + 1

    projection = project(env)
    assert projection.status == "PROJECTED"
    after = head_bundle(env)
    assert after.storage_revision == base_run + 2
    assert after.bundle.run.state == "COMPLETED"
    assert after.bundle.artifacts == (env.record,)
    assert head_task(env).task.result_artifact_refs == (env.reference,)


def test_two_processes_projecting_one_base_replay_a_single_write(tmp_path: Path) -> None:
    env = _prepared(tmp_path)
    base = head_bundle(env).storage_revision
    children = [
        subprocess.Popen(
            [sys.executable, str(WORKER), str(env.root), "sync", "project", "primary"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_worker_env(),
        )
        for _ in range(2)
    ]
    outputs = [child.communicate(timeout=90) for child in children]
    assert [child.returncode for child in children] == [0, 0], outputs
    assert [out[0].strip() for out in outputs] == [f"OK PROJECTED {base + 1}"] * 2, outputs
    assert head_bundle(env).storage_revision == base + 1
    assert project(env).status == "ALREADY_PROJECTED"


def _race(env: Env, kinds: tuple[str, str]) -> dict[str, tuple[int, str]]:
    """Start both kinds at a barrier; the first one writes at once, the second a second later."""
    stages = ("sync_first", "sync_second")
    children = [
        subprocess.Popen(
            [sys.executable, str(WORKER), str(env.root), stage, kind, "primary"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_worker_env(),
        )
        for kind, stage in zip(kinds, stages, strict=True)
    ]
    outputs = [child.communicate(timeout=90) for child in children]
    return {
        kind: (child.returncode, out[0].strip())
        for kind, child, out in zip(kinds, children, outputs, strict=True)
    }


def test_projector_winning_the_run_cas_refuses_the_publisher_as_terminal(tmp_path: Path) -> None:
    env = _prepared(tmp_path)
    base = head_bundle(env).storage_revision

    results = _race(env, ("project", "publish"))

    assert results["project"] == (0, f"OK PROJECTED {base + 1}"), results
    assert results["publish"] == (3, "CONFLICT"), results
    assert head_bundle(env).storage_revision == base + 1
    assert head_bundle(env).bundle.run.state == "COMPLETED"
    assert head_bundle(env).bundle.artifacts == ()
    assert head_task(env).task.result_artifact_refs == ()
    snapshot = fingerprint(env)
    with pytest.raises(ArtifactPublicationIneligible):
        publish(env)
    assert fingerprint(env) == snapshot
    assert project(env).status == "ALREADY_PROJECTED"


def test_publisher_winning_the_run_cas_makes_the_projector_lose_then_converge(
    tmp_path: Path,
) -> None:
    env = _prepared(tmp_path)
    base = head_bundle(env).storage_revision

    results = _race(env, ("publish", "project"))

    assert results["publish"][0] == 0 and results["publish"][1].startswith("OK"), results
    assert results["project"] == (3, "CONFLICT"), results
    assert head_bundle(env).storage_revision == base + 1
    assert head_bundle(env).bundle.run.state == "PENDING"
    assert head_task(env).task.result_artifact_refs == (env.reference,)

    projection = project(env)
    assert projection.status == "PROJECTED"
    final = head_bundle(env)
    assert final.storage_revision == base + 2
    assert final.bundle.artifacts == (env.record,)
    assert final.bundle.run.state == "COMPLETED"
    assert head_task(env).task.result_artifact_refs == (env.reference,)


def test_n1_violation_is_raised_by_the_explicit_check_not_a_model_error(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    _bad_action_before_bundle_created(env)
    with pytest.raises(RunProjectionInconsistentEvidence, match="outside its Action") as raised:
        project(env)
    assert raised.value.__cause__ is None
