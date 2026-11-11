"""Shared real-store fixtures for the PRODUCT projection and closure tests (M2-03d2).

A PRODUCT Task with a multi-Agent snapshot over real disposable SQLite stores: configuration,
execution, live-action invocation journal (format 2), artifact content and Task journal. Raw
helpers write immutable facts directly because no runner exists yet.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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
from agent_harness.contracts.evaluation import (
    ProductChangeReport,
    UserReviewPlan,
    UserReviewReport,
    encode_change_report,
    encode_review_report,
    product_task_input_sha256,
)
from agent_harness.core.product_projection import StepDecision
from agent_harness.providers import FakeProviderAdapter, ProviderAdapterResult
from agent_harness.providers.base import LiveActionDecision
from agent_harness.state import (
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
)
from agent_harness.state.tasks import TaskReviewDecision

BASE = datetime(2026, 4, 1, 12, tzinfo=UTC)
PROVIDER = FakeProviderAdapter.identity
COMMIT_A = "a" * 40
COMMIT_B = "b" * 40
RESULT_BYTES = encode_change_report(
    ProductChangeReport(
        project_id="project.product",
        task_id="task.product",
        branch_name="task/product",
        base_commit_id="0" * 40,
        head_commit_id="a" * 40,
        diff_stat="1 file changed, 3 insertions(+)",
        final_message="Implemented the requested change.",
    )
)
PROJECT = "project.product"
TASK = "task.product"
RUN = "run.product"


def at(seconds: int) -> datetime:
    return BASE + timedelta(seconds=seconds)


def make_config() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=PROJECT,
        config_revision=1,
        name="Product fixture",
        workspace_ref="task-workspace",
        project_type="test",
        enabled_role_ids=("role.dev", "role.other"),
        enabled_agent_ids=("agent.alpha", "agent.beta", "agent.gamma"),
    )
    roles = (
        RoleDefinition(role_id="role.dev", revision=1, name="Developer fixture"),
        RoleDefinition(role_id="role.other", revision=1, name="Other fixture"),
    )
    profiles = tuple(
        AccountProfile(
            profile_id=f"profile.{name}",
            revision=1,
            name=f"Profile {name}",
            provider_id=PROVIDER.provider_id,
        )
        for name in ("alpha", "beta", "gamma")
    )
    agents = tuple(
        AgentDefinition(
            agent_id=f"agent.{name}",
            revision=1,
            name=f"Agent {name}",
            role_id=role,
            role_revision=1,
            provider_id=PROVIDER.provider_id,
            profile_id=f"profile.{name}",
        )
        for name, role in (("alpha", "role.dev"), ("beta", "role.dev"), ("gamma", "role.other"))
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.product",
        created_at=at(-300),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.product", revision=1, text="Harness fixture instructions"
        ),
        project=project,
        roles=roles,
        agents=agents,
        profiles=profiles,
    )


def make_task(config: ConfigurationSnapshot, **changes: Any) -> TaskRecord:
    values: dict[str, Any] = {
        "project_id": PROJECT,
        "task_id": TASK,
        "snapshot_id": config.snapshot_id,
        "goal": "Implement the requested change on a branch.",
        "constraints": ("Stay inside the workspace.",),
        "acceptance_criteria": ("The change is committed on the Task branch.",),
        "state": "PENDING",
        "created_at": at(-200),
        "updated_at": at(-200),
        "runner_kind": "PRODUCT",
    }
    values.update(changes)
    return TaskRecord.model_validate(values)


@dataclass
class ProductEnv:
    root: Path
    config: ConfigurationSnapshot
    configuration_store: SQLiteConfigurationStore
    execution_store: SQLiteExecutionStore
    invocation_store: SQLiteProviderInvocationStore
    content_store: SQLiteArtifactContentStore
    task_store: SQLiteTaskStore
    scope: RunScope
    key: TaskKey
    plan_pin: str

    def ports(self, **overrides: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "execution_store": self.execution_store,
            "invocation_history": self.invocation_store,
            "task_store": self.task_store,
            "live_actions": self.invocation_store,
        }
        arguments.update(overrides)
        return arguments

    def closer(self, **overrides: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "task_store": self.task_store,
            "execution_store": self.execution_store,
            "invocation_history": self.invocation_store,
            "content_store": self.content_store,
        }
        arguments.update(overrides)
        return arguments

    def reopen_tasks(self) -> SQLiteTaskStore:
        return SQLiteTaskStore(
            self.root / "tasks.sqlite",
            self.configuration_store,
            self.execution_store,
            invocation_history=self.invocation_store,
            content_store=self.content_store,
        )


def make_env(
    tmp_path: Path,
    *,
    task_runner_kind: str = "PRODUCT",
    start: bool = True,
    initial_step: bool = True,
    initial_attempts: tuple[tuple[str, int, int, int], ...] = (),
) -> ProductEnv:
    root = tmp_path / "product"
    root.mkdir(parents=True)
    config = make_config()
    configuration_store = SQLiteConfigurationStore(root / "configuration.sqlite")
    configuration_store.save_project_revision(config.project, None)
    configuration_store.save_snapshot(config)
    execution_store = SQLiteExecutionStore(root / "execution.sqlite", configuration_store)
    invocation_store = SQLiteProviderInvocationStore(
        root / "invocations.sqlite", execution_store, format_version=4
    )
    content_store = SQLiteArtifactContentStore(root / "artifacts.sqlite")
    task_store = SQLiteTaskStore(
        root / "tasks.sqlite",
        configuration_store,
        execution_store,
        invocation_history=invocation_store,
        content_store=content_store,
    )
    scope = RunScope(project_id=PROJECT, task_id=TASK, run_id=RUN)
    pending = make_task(config, runner_kind=task_runner_kind)
    plan_pin = UserReviewPlan(
        task_input_sha256=product_task_input_sha256(make_task(config))
    ).plan_sha256
    task_store.write_task(
        TaskWriteRequest(
            write_id="task.create",
            task=pending,
            evaluation_plan_sha256=plan_pin,
            reason="Create product Task.",
        )
    )
    initial_records = tuple(
        AttemptRecord(
            attempt_id=attempt_id,
            scope=scope,
            step_id="step.one",
            agent_id="agent.alpha",
            provider_id=PROVIDER.provider_id,
            profile_id="profile.alpha",
            attempt_number=number,
            outcome="RUNNING",
            created_at=at(created),
            started_at=at(started),
            updated_at=at(started),
        )
        for attempt_id, number, created, started in initial_attempts
    )
    initial_stamp = max((at(-100), *(item.updated_at for item in initial_records)))
    run = RunRecord(
        scope=scope,
        snapshot_id=config.snapshot_id,
        state="RUNNING",
        created_at=at(-150),
        updated_at=initial_stamp,
    )
    step = StepRecord(
        step_id="step.one",
        scope=scope,
        description="Developer work",
        agent_id="agent.alpha",
        state="RUNNING",
        created_at=at(-140),
        updated_at=initial_stamp,
    )
    bundle = ExecutionBundle(
        snapshot=config,
        task=pending.model_copy(update={"updated_at": initial_stamp}),
        run=run,
        steps=(step,) if initial_step else (),
        attempts=initial_records,
    )
    execution_store.write_run_bundle(
        ExecutionWriteRequest(write_id="run.initial", bundle=bundle, expected_revision=None)
    )
    env = ProductEnv(
        root=root,
        config=config,
        configuration_store=configuration_store,
        execution_store=execution_store,
        invocation_store=invocation_store,
        content_store=content_store,
        task_store=task_store,
        scope=scope,
        key=TaskKey(project_id=PROJECT, task_id=TASK),
        plan_pin=plan_pin,
    )
    if start:
        write_task(
            env,
            state="RUNNING",
            updated_at=max(at(-90), initial_stamp),
            current_run=scope,
            reason="Start product Task.",
        )
    return env


# ---------------------------------------------------------------------------
# Heads and raw writes
# ---------------------------------------------------------------------------


def head_bundle(env: ProductEnv) -> StoredExecutionBundle:
    stored = env.execution_store.get_run_bundle(env.scope)
    assert stored is not None
    return stored


def head_task(env: ProductEnv) -> StoredTaskRecord:
    stored = env.task_store.get_task(env.key)
    assert stored is not None
    return stored


def restamp(data: dict[str, Any], when: datetime) -> None:
    """Raise the Step, Run and bundled Task update stamps so a rewritten fact fits its parents."""
    for step in data["steps"]:
        step["updated_at"] = max(step["updated_at"], when)
    data["run"]["updated_at"] = max(data["run"]["updated_at"], when)
    data["task"]["updated_at"] = max(data["task"]["updated_at"], when)


def rewrite_run(
    env: ProductEnv, mutate: Callable[[dict[str, Any]], None], name: str | None = None
) -> ExecutionWriteReceipt:
    head = head_bundle(env)
    data = head.bundle.model_dump(mode="python")
    mutate(data)
    return env.execution_store.write_run_bundle(
        ExecutionWriteRequest(
            write_id=name or f"test.run.{head.storage_revision + 1}",
            bundle=ExecutionBundle.model_validate(data),
            expected_revision=head.storage_revision,
        )
    )


def write_task(
    env: ProductEnv,
    *,
    store: Any = None,
    reason: str = "Test write.",
    review: TaskReviewDecision | None | str = "keep",
    closure: Any = None,
    current_run: RunScope | None | str = "keep",
    **changes: Any,
) -> TaskWriteReceipt:
    """Write a Task revision built from the head with `changes` applied (raw, any transition)."""
    target = env.task_store if store is None else store
    head = target.get_task(env.key)
    previous = None if head is None else head
    data = {} if previous is None else previous.task.model_dump(mode="python")
    data.update(changes)
    task = TaskRecord.model_validate(data)
    return target.write_task(
        TaskWriteRequest(
            write_id=f"test.task.{0 if previous is None else previous.storage_revision + 1}",
            task=task,
            current_run=(
                (None if previous is None else previous.current_run)
                if current_run == "keep"
                else current_run  # type: ignore[arg-type]
            ),
            evaluation_plan_sha256=env.plan_pin,
            closure=closure,
            reason=reason,
            expected_revision=None if previous is None else previous.storage_revision,
            review=(None if previous is None else previous.review) if review == "keep" else review,  # type: ignore[arg-type]
        )
    )


def set_task_state(env: ProductEnv, state: str, seconds: int = 1) -> TaskWriteReceipt:
    head = head_task(env)
    return write_task(
        env,
        state=state,
        updated_at=head.task.updated_at + timedelta(seconds=seconds),
    )


# ---------------------------------------------------------------------------
# Attempts, invocations and receipts
# ---------------------------------------------------------------------------


def add_attempt(
    env: ProductEnv,
    attempt_id: str,
    *,
    step_id: str = "step.one",
    number: int = 1,
    agent: str = "alpha",
    created: int = -80,
    outcome: str = "PENDING",
    started: int | None = None,
) -> None:
    """Append one Attempt (and raise its Step and Run stamps) in a new Run revision."""
    created_at = at(created)
    stamp = created_at if started is None else max(created_at, at(started))

    def mutate(data: dict[str, Any]) -> None:
        item: dict[str, Any] = {
            "attempt_id": attempt_id,
            "scope": env.scope.model_dump(mode="python"),
            "step_id": step_id,
            "agent_id": f"agent.{agent}",
            "provider_id": PROVIDER.provider_id,
            "profile_id": f"profile.{agent}",
            "attempt_number": number,
            "outcome": outcome,
            "created_at": created_at,
            "updated_at": stamp,
        }
        if started is not None:
            item["started_at"] = at(started)
        data["attempts"] = [*data["attempts"], item]
        for step in data["steps"]:
            if step["step_id"] == step_id:
                step["updated_at"] = max(step["updated_at"], stamp)
        data["run"]["updated_at"] = max(data["run"]["updated_at"], stamp)
        data["task"]["updated_at"] = max(data["task"]["updated_at"], stamp)

    rewrite_run(env, mutate)


def make_plan(
    env: ProductEnv,
    attempt_id: str,
    *,
    step_id: str = "step.one",
    agent: str = "alpha",
    live: bool = True,
) -> ProviderInvocationPlan:
    request = ProviderExecutionRequest(
        request_id=f"request.{attempt_id.split('.', 1)[1]}",
        snapshot_id=env.config.snapshot_id,
        scope=env.scope,
        step_id=step_id,
        attempt_id=attempt_id,
        agent_id=f"agent.{agent}",
        profile_id=f"profile.{agent}",
        provider=PROVIDER,
        instructions="Explicit test-only request",
        workspace_ref=env.config.project.workspace_ref,
        timeout_seconds=30,
        required_capability_ids=("execution.fake_fixture",),
    )
    return ProviderInvocationPlan(
        request=request, live_actions="PROVIDER_REQUESTED" if live else "NONE"
    )


def live_intent(plan: ProviderInvocationPlan, name: str) -> ActionIntent:
    request = plan.request
    return ActionIntent(
        action_id=f"action.{name}",
        scope=request.scope,
        step_id=request.step_id,
        attempt_id=request.attempt_id,
        agent_id=request.agent_id,
        snapshot_id=request.snapshot_id,
        operation="codex.command_execution.approve",
        target="make test",
        arguments_json='{"itemId":"cmd-1"}',
    )


def add_action(env: ProductEnv, intent: ActionIntent, created: int = -70) -> None:
    def mutate(data: dict[str, Any]) -> None:
        record = ActionRecord(intent=intent, created_at=at(created), updated_at=at(created))
        data["actions"] = [*data["actions"], record.model_dump(mode="python")]
        for item in data["attempts"]:
            if item["attempt_id"] == intent.attempt_id:
                item["updated_at"] = max(item["updated_at"], at(created))
        for step in data["steps"]:
            if step["step_id"] == intent.step_id:
                step["updated_at"] = max(step["updated_at"], at(created))
        data["run"]["updated_at"] = max(data["run"]["updated_at"], at(created))
        data["task"]["updated_at"] = max(data["task"]["updated_at"], at(created))

    rewrite_run(env, mutate)


def journal_allow(
    env: ProductEnv, plan: ProviderInvocationPlan, intent: ActionIntent, *, allowed: bool = True
) -> None:
    env.invocation_store.record_live_intent(plan.key, intent)
    decision = LiveActionDecision(
        source="AUTHORIZER" if allowed else "ADAPTER_DECLINED",
        allowed=allowed,
        reason="confined to the workspace" if allowed else "declined",
        answer_json='{"decision":"accept"}' if allowed else '{"decision":"decline"}',
    )
    env.invocation_store.record_live_decision(plan.key, intent, decision)


def make_result(
    plan: ProviderInvocationPlan, outcome: str = "SUCCEEDED", *, base: int = -60, **changes: Any
) -> ProviderExecutionResult:
    values: dict[str, Any] = {
        "request_id": plan.request.request_id,
        "scope": plan.request.scope,
        "attempt_id": plan.request.attempt_id,
        "outcome": outcome,
        "started_at": at(base),
        "finished_at": at(base + 10),
        "observed_at": at(base + 11),
        "process_terminated": True,
        "effects": "NONE",
    }
    values.update(changes)
    return ProviderExecutionResult.model_validate(values)


def make_action_record(
    intent: ActionIntent, outcome: str = "SUCCEEDED", *, base: int = -58, **changes: Any
) -> ActionRecord:
    values: dict[str, Any] = {
        "intent": intent,
        "outcome": outcome,
        "created_at": at(-70),
        "updated_at": at(base + 2),
    }
    if outcome == "SUCCEEDED":
        values["dispatched_at"] = at(base)
        values["finished_at"] = at(base + 2)
    elif outcome in {"FAILED", "CANCELLED"}:
        values["finished_at"] = at(base + 2)
    elif outcome == "DISPATCHED":
        values["dispatched_at"] = at(base)
    values.update(changes)
    return ActionRecord.model_validate(values)


def dispatch(env: ProductEnv, plan: ProviderInvocationPlan) -> None:
    env.invocation_store.register_invocation(plan)
    env.invocation_store.mark_dispatched(plan.key)


def receive(
    env: ProductEnv,
    plan: ProviderInvocationPlan,
    result: ProviderExecutionResult | None,
    *actions: ActionRecord,
) -> None:
    dispatch(env, plan)
    env.invocation_store.record_response(
        plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=plan.request, result=result), actions=actions
        ),
    )


def record_attempt_receipt(
    env: ProductEnv,
    attempt_id: str,
    outcome: str = "SUCCEEDED",
    *,
    step_id: str = "step.one",
    number: int = 1,
    agent: str = "alpha",
    base: int = -60,
    **result_changes: Any,
) -> ProviderInvocationPlan:
    """Record a settled invocation receipt for an Attempt already in the Run bundle."""
    plan = make_plan(env, attempt_id, step_id=step_id, agent=agent)
    receive(env, plan, make_result(plan, outcome, base=base, **result_changes))
    return plan


def run_attempt(
    env: ProductEnv,
    attempt_id: str,
    outcome: str = "SUCCEEDED",
    *,
    step_id: str = "step.one",
    number: int = 1,
    agent: str = "alpha",
    created: int = -80,
    base: int = -60,
    running: bool = True,
    **result_changes: Any,
) -> ProviderInvocationPlan:
    """An Attempt with a settled receipt of the given outcome (no live action)."""
    add_attempt(
        env,
        attempt_id,
        step_id=step_id,
        number=number,
        agent=agent,
        created=created,
        outcome="RUNNING" if running else "PENDING",
        started=base if running else None,
    )
    if running:
        return record_attempt_receipt(
            env,
            attempt_id,
            outcome,
            step_id=step_id,
            number=number,
            agent=agent,
            base=base,
            **result_changes,
        )
    plan = make_plan(env, attempt_id, step_id=step_id, agent=agent)
    receive(
        env,
        plan,
        make_result(plan, outcome, base=base, started_at=None, **result_changes),
    )
    return plan


CONTINUE = StepDecision(kind="CONTINUE")
END = StepDecision(kind="END")


def switch_to(agent: str, step_id: str = "step.two", seconds: int = 100) -> StepDecision:
    return StepDecision(
        kind="SWITCH",
        decided_at=at(seconds),
        next_step_id=step_id,
        next_agent_id=f"agent.{agent}",
        next_description="Developer work on another profile",
    )


# ---------------------------------------------------------------------------
# Artifacts, review and closure helpers
# ---------------------------------------------------------------------------


def make_record(
    env: ProductEnv,
    artifact_id: str,
    content: bytes,
    created: int,
    media_type: str = "text/plain",
) -> ArtifactRecord:
    digest = hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=artifact_id,
        scope=env.scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type=media_type,
        created_at=at(created),
    )


def publish_raw(
    env: ProductEnv,
    artifact_id: str,
    content: bytes,
    created: int,
    category: str = "result_artifact_refs",
) -> ArtifactReference:
    """Save bytes, append the record to the Run and declare the reference in the Task journal."""
    record = make_record(env, artifact_id, content, created)
    env.content_store.save_artifact(record, content)

    def mutate(data: dict[str, Any]) -> None:
        data["artifacts"] = [*data["artifacts"], record.model_dump(mode="python")]
        data["run"]["updated_at"] = max(data["run"]["updated_at"], record.created_at)
        data["task"]["updated_at"] = max(data["task"]["updated_at"], record.created_at)

    rewrite_run(env, mutate)
    reference = ArtifactReference(artifact_id=artifact_id, scope=env.scope)
    head = head_task(env)
    changes: dict[str, Any] = {category: (*getattr(head.task, category), reference)}
    write_task(env, updated_at=max(head.task.updated_at, record.created_at), **changes)
    return reference


def make_review(
    env: ProductEnv,
    result_ref: ArtifactReference,
    *,
    decision: str = "APPROVED",
    head_commit: str = COMMIT_A,
    content: bytes = RESULT_BYTES,
    decided: int = 50,
) -> TaskReviewDecision:
    return TaskReviewDecision(
        decision=decision,  # type: ignore[arg-type]
        actor_id="user.reviewer",
        decided_at=at(decided),
        result_artifact=result_ref,
        result_artifact_sha256=hashlib.sha256(content).hexdigest(),
        head_commit_id=head_commit,
    )


def record_review_decision(env: ProductEnv, review: TaskReviewDecision) -> None:
    """RUNNING -> WAITING_FOR_APPROVAL, the stored decision, then back to RUNNING."""
    head = head_task(env)
    when = max(head.task.updated_at, at(40))
    write_task(env, state="WAITING_FOR_APPROVAL", updated_at=when, reason="Await review.")
    write_task(env, updated_at=at(51), review=review, reason="Record the review decision.")
    write_task(env, state="RUNNING", updated_at=at(52), reason="Resume to close from the decision.")


def make_report(env: ProductEnv, review: TaskReviewDecision, **changes: Any) -> UserReviewReport:
    task = head_task(env).task
    digest = product_task_input_sha256(task)
    values: dict[str, Any] = {
        "project_id": PROJECT,
        "task_id": TASK,
        "snapshot_id": env.config.snapshot_id,
        "task_input_sha256": digest,
        "plan": UserReviewPlan(task_input_sha256=digest),
        "decision": review.decision,
        "actor_id": review.actor_id,
        "decided_at": review.decided_at,
        "result_artifact": review.result_artifact,
        "result_artifact_sha256": review.result_artifact_sha256,
        "head_commit_id": review.head_commit_id,
    }
    values.update(changes)
    return UserReviewReport.model_validate(values)


def publish_report(
    env: ProductEnv,
    report: UserReviewReport,
    artifact_id: str = "artifact.review",
    created: int = 60,
) -> ArtifactReference:
    return publish_raw(
        env,
        artifact_id,
        encode_review_report(report),
        created,
        category="validation_artifact_refs",
    )


def build_completed_ready(
    env: ProductEnv,
    *,
    decision: str = "APPROVED",
    head_commit: str = COMMIT_A,
    end_run: bool = True,
) -> TaskReviewDecision:
    """One successful Attempt, ended Step, published result, stored review, report, ended Run."""
    from agent_harness.core.product_projection import (
        RunDecision,
        end_product_run,
        project_product_attempt,
    )

    run_attempt(env, "attempt.one")
    project_product_attempt(env.scope, "attempt.one", END, **env.ports())
    result_ref = publish_raw(env, "artifact.result", RESULT_BYTES, 30)
    review = make_review(env, result_ref, decision=decision, head_commit=head_commit)
    record_review_decision(env, review)
    publish_report(env, make_report(env, review))
    if end_run:
        end_product_run(
            env.scope,
            RunDecision(state="COMPLETED", decided_at=at(70)),
            execution_store=env.execution_store,
            task_store=env.task_store,
        )
    return review
