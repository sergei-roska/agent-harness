"""Owner delivery and Task outcome for durable Product cancellation requests."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from product_runner_support import (
    NOW,
    PROJECT,
    RunnerEnv,
    ScriptedAdapter,
    make_env,
    submit,
)

from agent_harness.contracts import (
    ProductTaskCancellationRequest,
    ProductTaskResumeRequest,
    TaskRecord,
)
from agent_harness.contracts.evaluation import UserReviewPlan, product_task_input_sha256
from agent_harness.core.product_runner import ProductTaskCancellationResult
from agent_harness.core.product_runner_types import RunnerOutcome
from agent_harness.runtime.product_owner import (
    ProductRuntimeOwnerLoop,
    _MonitoredProductTaskResumeRunner,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_task_cancellation_reconciliation import (
    ProductTaskCancellationReconciler,
)
from agent_harness.state import (
    SQLiteProductTaskCancellationStore,
    SQLiteProductTaskResumeStore,
    TaskKey,
    TaskWriteRequest,
)


def cancellation_store(path: Path) -> SQLiteProductTaskCancellationStore:
    return SQLiteProductTaskCancellationStore.initialize(path)


@pytest.fixture(autouse=True)
def restore_agent_permits() -> Iterator[None]:
    from agent_harness.core import product_runner, product_runner_select

    original = product_runner_select.agent_permits
    original_runner = getattr(product_runner, "agent_permits")
    original_to_thread = asyncio.to_thread
    yield
    product_runner_select.agent_permits = original
    setattr(product_runner, "agent_permits", original_runner)
    asyncio.to_thread = original_to_thread


def register_cancellation(
    store: SQLiteProductTaskCancellationStore,
    task_id: str = "task.one",
    request_id: str = "cancel.request",
) -> Any:
    request = ProductTaskCancellationRequest(
        project_id=PROJECT,
        task_id=task_id,
        client_request_id=request_id,
    )
    return store.register(request.canonical_request_json.encode("ascii"))


def register_resume(store: SQLiteProductTaskResumeStore) -> Any:
    request = ProductTaskResumeRequest(
        project_id=PROJECT,
        task_id="task.one",
        client_request_id="resume.request",
    )
    return store.register(request.canonical_request_json.encode("ascii"))


def use_inline_store_calls(env: RunnerEnv) -> None:
    """Keep SQLite calls on-loop where this sandbox cannot wake its selector from workers."""
    from agent_harness.core import product_runner, product_runner_select

    async def inline_call(function: Any, /, *args: Any, **kwargs: Any) -> Any:
        return function(*args, **kwargs)

    async def inline_agent_permits(
        catalog: Any, agent: Any, role_id: str, role_revision: int
    ) -> bool:
        return bool(
            catalog.get_live_restrictions(role_id, role_revision, agent.profile_id).permits_attempt
        )

    async def inline_to_thread(function: Any, /, *args: Any, **kwargs: Any) -> Any:
        return function(*args, **kwargs)

    setattr(env.runner, "_call", inline_call)
    setattr(product_runner_select, "agent_permits", inline_agent_permits)
    setattr(product_runner, "agent_permits", inline_agent_permits)
    asyncio.to_thread = inline_to_thread


async def to_review(env: RunnerEnv) -> Any:
    use_inline_store_calls(env)
    await submit(env)
    env.factory_queue.append(env.scripted(write={"greeting.txt": "hello\n"}, message="All done."))
    return await env.runner.run(env.key())


async def test_cancellation_closes_review_waiting_task_and_preserves_attempt_facts(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    assert (await to_review(env)).status == "WAITING_FOR_APPROVAL"
    before = env.bundle()
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)

    result = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)

    assert result.status == "CLOSED"
    assert result.task_state == "CANCELLED"
    assert env.head().task.state == "CANCELLED"
    assert env.head().closure is not None
    after = env.bundle()
    assert after.run.state == "CANCELLED"
    assert after.steps[-1].state == "CANCELLED"
    assert after.attempts == before.attempts

    repeated = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)
    assert repeated.status == "UNCHANGED"
    assert env.bundle().attempts == before.attempts


async def test_cancellation_closes_pending_task_without_creating_a_run(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    use_inline_store_calls(env)
    task = TaskRecord(
        project_id=PROJECT,
        task_id="task.pending",
        snapshot_id=env.snapshot.snapshot_id,
        goal="Build a small feature.",
        acceptance_criteria=("The feature works.",),
        created_at=NOW,
        updated_at=NOW,
        runner_kind="PRODUCT",
    )
    evaluation_plan = UserReviewPlan(task_input_sha256=product_task_input_sha256(task)).plan_sha256
    env.task_store.write_task(
        TaskWriteRequest(
            write_id="task.pending.create",
            task=task,
            evaluation_plan_sha256=evaluation_plan,
            reason="Create pending Product Task.",
        )
    )
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store, "task.pending")
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)

    result = await env.runner.cancel_task(
        request, env.key("task.pending"), store, owner_generation=7
    )

    assert result.status == "CLOSED" and result.task_state == "CANCELLED"
    head = env.task_store.get_task(env.key("task.pending"))
    assert head is not None and head.current_run is None
    assert head.task.state == "CANCELLED"


async def test_retained_review_decision_precedes_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env(tmp_path)
    assert (await to_review(env)).status == "WAITING_FOR_APPROVAL"
    from agent_harness.core import product_runner as product_runner_module

    def fail_run_end(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated interruption after review report")

    with monkeypatch.context() as scoped:
        scoped.setattr(product_runner_module, "end_product_run", fail_run_end)
        with pytest.raises(RuntimeError, match="after review report"):
            await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert env.head().review is not None
    assert env.head().task.state == "RUNNING"
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)

    result = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)

    assert result.status == "CLOSED"
    assert result.task_state == "COMPLETED"
    assert env.bundle().run.state == "COMPLETED"
    assert env.bundle().attempts[-1].outcome == "SUCCEEDED"


async def test_unresolved_attempt_parks_cancellation_and_repeats_only_on_new_facts(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)
    await submit(env)
    env.factory_queue.append(env.scripted(raise_error=RuntimeError("ambiguous provider result")))
    crashed = await env.runner.run(env.key())
    assert crashed.status == "RECOVERING"

    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    first = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)
    second = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)

    assert first.status == "RECOVERY_PARKED"
    assert second.status == "UNCHANGED"
    assert env.head().task.state == "RECOVERING"
    assert env.bundle().run.state == "RUNNING"
    assert env.bundle().attempts[-1].outcome == "UNKNOWN"


async def test_pre_invocation_attempt_is_retired_before_task_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = make_env(tmp_path)
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)
    await submit(env)
    env.factory_queue.append(env.scripted())

    def fail_before_invocation(_plan: Any) -> Any:
        raise RuntimeError("simulated crash before invocation registration")

    with monkeypatch.context() as scoped:
        scoped.setattr(env.invocation_store, "register_invocation", fail_before_invocation)
        with pytest.raises(RuntimeError, match="before invocation registration"):
            await env.runner.run(env.key())

    before = env.bundle()
    assert before.attempts[-1].outcome == "PENDING"
    assert (
        env.invocation_store.get_invocation_for_attempt(
            before.run.scope, before.attempts[-1].attempt_id
        )
        is None
    )
    env.factory_queue.append(env.scripted())

    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    result = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)

    assert result.status == "CLOSED" and result.task_state == "CANCELLED"
    after = env.bundle()
    assert after.attempts[-1].outcome == "FAILED"
    invocation = env.invocation_store.get_invocation_for_attempt(
        after.run.scope, after.attempts[-1].attempt_id
    )
    assert invocation is not None and invocation.receipt is not None
    assert invocation.receipt.response.exchange.result is not None
    assert invocation.receipt.response.exchange.result.error is not None
    assert invocation.receipt.response.exchange.result.error.kind == "NOT_STARTED"
    assert after.run.state == "CANCELLED"
    assert env.head().task.state == "CANCELLED"


async def test_settled_receipt_actions_are_projected_before_cancellation_closure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_harness.providers import ActionPolicyDecision

    async def allow(_intent: Any) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="test approval")

    env = make_env(tmp_path, authorizer=allow)
    use_inline_store_calls(env)
    await submit(env)
    env.factory_queue.append(env.scripted(approvals=("make test",), write={"greeting.txt": "x\n"}))

    async def interrupted_finish(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("crash after response receipt")

    monkeypatch.setattr(env.runner, "_finish_attempt", interrupted_finish)
    with pytest.raises(RuntimeError, match="crash after response receipt"):
        await env.runner.run(env.key())

    before = env.bundle()
    assert before.actions == ()
    rows = env.invocation_store.get_live_actions_for_attempt(
        before.run.scope, before.attempts[-1].attempt_id
    )
    assert [item.kind for item in rows] == ["INTENT", "DECISION"]

    cancellation_db = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(cancellation_db)
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)

    result = await env.runner.cancel_task(request, env.key(), cancellation_db, owner_generation=7)

    assert result.status == "CLOSED" and result.task_state == "CANCELLED"
    after = env.bundle()
    assert after.run.state == "CANCELLED"
    assert after.steps[-1].state == "CANCELLED"
    assert [item.intent.target for item in after.actions] == ["make test"]
    assert [item.outcome for item in after.actions] == ["SUCCEEDED"]


class _QueueRunner:
    project_id = PROJECT

    def __init__(self) -> None:
        self.request_ids: list[str] = []

    async def cancel_task(
        self,
        request: Any,
        _key: Any,
        _store: Any,
        *,
        owner_generation: int,
    ) -> ProductTaskCancellationResult:
        assert owner_generation == 7
        request_id = request.request.client_request_id
        self.request_ids.append(request_id)
        if request_id == "cancel.first":
            return ProductTaskCancellationResult(status="UNCHANGED", task_state="RECOVERING")
        if request_id == "cancel.terminal":
            return ProductTaskCancellationResult(status="UNCHANGED", task_state="CANCELLED")
        return ProductTaskCancellationResult(status="CLOSED", task_state="CANCELLED")


async def test_project_queue_preserves_uninspected_page_rows_after_mutation(
    tmp_path: Path,
) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    register_cancellation(store, "task.first", "cancel.first")
    register_cancellation(store, "task.second", "cancel.second")
    register_cancellation(store, "task.third", "cancel.third")
    runner = _QueueRunner()
    reconciler = ProductTaskCancellationReconciler(
        project_id=PROJECT,
        cancellation_store=store,
        runner=runner,
        owner_generation=7,
    )

    first = await reconciler.reconcile_one()
    second = await reconciler.reconcile_one()

    assert first.status == "CLOSED" and first.request_id == "cancel.second"
    assert second.status == "CLOSED" and second.request_id == "cancel.third"
    assert runner.request_ids == ["cancel.first", "cancel.second", "cancel.third"]


async def test_project_queue_remembers_unchanged_terminal_cancellation(tmp_path: Path) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    register_cancellation(store, "task.terminal", "cancel.terminal")
    runner = _QueueRunner()
    reconciler = ProductTaskCancellationReconciler(
        project_id=PROJECT,
        cancellation_store=store,
        runner=runner,
        owner_generation=7,
    )

    assert (await reconciler.reconcile_one()).status == "IDLE"
    assert (await reconciler.reconcile_one()).status == "IDLE"
    assert runner.request_ids == ["cancel.terminal"]


async def test_owner_completes_coordinated_project_sweep_after_early_mutation(
    tmp_path: Path,
) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    project_ids = ("project.alpha", "project.beta")
    for sequence in range(65):
        for project_id in project_ids:
            request = ProductTaskCancellationRequest(
                project_id=project_id,
                task_id=f"task.{project_id.rsplit('.', 1)[-1]}.{sequence}",
                client_request_id=f"cancel.{project_id.rsplit('.', 1)[-1]}.{sequence}",
            )
            store.register(request.canonical_request_json.encode("ascii"))

    class ProjectRunner:
        def __init__(self, project_id: str) -> None:
            self.project_id = project_id
            self.closed_once = False

        async def cancel_task(
            self,
            request: Any,
            _key: Any,
            _store: Any,
            *,
            owner_generation: int,
        ) -> ProductTaskCancellationResult:
            assert owner_generation == 7
            if (
                self.project_id == "project.alpha"
                and request.request.task_id == "task.alpha.63"
                and not self.closed_once
            ):
                self.closed_once = True
                return ProductTaskCancellationResult(status="CLOSED", task_state="CANCELLED")
            return ProductTaskCancellationResult(status="UNCHANGED", task_state="RECOVERING")

    reconcilers = tuple(
        ProductTaskCancellationReconciler(
            project_id=project_id,
            cancellation_store=store,
            runner=ProjectRunner(project_id),
            owner_generation=7,
        )
        for project_id in project_ids
    )
    owner = object.__new__(ProductRuntimeOwnerLoop)
    setattr(owner, "_cancellation_reconcilers", reconcilers)
    setattr(owner, "_next_cancellation_project", 0)
    setattr(owner, "_cancellation_sweep_complete", set())

    outcomes = [await owner._reconcile_cancellation_queue() for _ in range(4)]

    assert outcomes[0] is not None and outcomes[0].status == "CLOSED"
    assert outcomes[1] is not None and outcomes[1].status == "SCANNING"
    assert outcomes[2] is None
    assert outcomes[3] is not None and outcomes[3].status == "SCANNING"


async def test_active_task_signal_drains_visit_before_owner_cancellation(tmp_path: Path) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    drained: list[str] = []

    class ActiveRunner(_QueueRunner):
        async def cancel_task(
            self,
            stored_request: Any,
            _key: Any,
            _store: Any,
            *,
            owner_generation: int,
        ) -> ProductTaskCancellationResult:
            assert stored_request == request
            assert owner_generation == 7
            assert drained == ["visit"]
            drained.append("cancel")
            return ProductTaskCancellationResult(status="CLOSED", task_state="CANCELLED")

    runner = ActiveRunner()
    owner = object.__new__(ProductRuntimeOwnerLoop)
    setattr(
        owner,
        "_generation",
        SimpleNamespace(
            resources=SimpleNamespace(task_cancellations=store),
            owner_identity=SimpleNamespace(generation=7),
            bindings=(SimpleNamespace(project_id=PROJECT, runner=runner),),
        ),
    )
    key = TaskKey(project_id=PROJECT, task_id="task.one")

    async def visit(cancellation: asyncio.Event | None) -> RunnerOutcome:
        assert cancellation is not None
        await cancellation.wait()
        drained.append("visit")
        return RunnerOutcome(status="DISPATCH_FENCED", task_state="RUNNING")

    result = await owner._run_task_visit_with_cancellation(key, visit, asyncio.Event())

    assert drained == ["visit", "cancel"]
    assert isinstance(result, RunnerOutcome)
    assert result.status == "DISPATCH_FENCED" and result.task_state == "RUNNING"


async def test_runtime_stop_wins_over_retained_active_task_cancellation(tmp_path: Path) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    register_cancellation(store)
    runner = _QueueRunner()
    owner = object.__new__(ProductRuntimeOwnerLoop)
    setattr(
        owner,
        "_generation",
        SimpleNamespace(
            resources=SimpleNamespace(task_cancellations=store),
            owner_identity=SimpleNamespace(generation=7),
            bindings=(SimpleNamespace(project_id=PROJECT, runner=runner),),
        ),
    )
    key = TaskKey(project_id=PROJECT, task_id="task.one")
    stop_event = asyncio.Event()
    stop_event.set()

    async def visit(cancellation: asyncio.Event | None) -> RunnerOutcome:
        assert cancellation is not None and cancellation.is_set()
        return RunnerOutcome(status="DISPATCH_FENCED", task_state="RUNNING")

    result = await owner._run_task_visit_with_cancellation(key, visit, stop_event)

    assert isinstance(result, RunnerOutcome) and result.status == "DISPATCH_FENCED"
    assert runner.request_ids == []


async def test_resume_delivery_uses_active_task_cancellation_monitor(tmp_path: Path) -> None:
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    register_cancellation(store)
    drained: list[str] = []

    class ResumeRunner(_QueueRunner):
        async def deliver_resume_request(
            self,
            _request: Any,
            _key: TaskKey,
            _resume_store: Any,
            *,
            runtime_id: str,
            owner_generation: int,
            cancellation: asyncio.Event | None = None,
        ) -> str:
            assert runtime_id == "runtime.one" and owner_generation == 7
            assert cancellation is not None
            await cancellation.wait()
            drained.append("resume")
            return "resume-result"

        async def reconcile_resume_claim(
            self,
            _request: Any,
            _key: TaskKey,
            _resume_store: Any,
            *,
            runtime_id: str,
            owner_generation: int,
        ) -> None:
            raise AssertionError((runtime_id, owner_generation))

        async def complete_drained_resume_claim(
            self,
            _request: Any,
            _key: TaskKey,
            _resume_store: Any,
            *,
            runtime_id: str,
            owner_generation: int,
        ) -> Any:
            assert runtime_id == "runtime.one" and owner_generation == 7
            assert drained == ["resume", "cancel"]
            drained.append("resume-claim")
            return SimpleNamespace(status="DELIVERED", claim=None)

        async def cancel_task(
            self,
            _request: Any,
            _key: Any,
            _store: Any,
            *,
            owner_generation: int,
        ) -> ProductTaskCancellationResult:
            assert owner_generation == 7 and drained == ["resume"]
            drained.append("cancel")
            return ProductTaskCancellationResult(status="CLOSED", task_state="CANCELLED")

    runner = ResumeRunner()
    owner = object.__new__(ProductRuntimeOwnerLoop)
    setattr(
        owner,
        "_generation",
        SimpleNamespace(
            resources=SimpleNamespace(task_cancellations=store),
            owner_identity=SimpleNamespace(generation=7),
            cancellation=asyncio.Event(),
            bindings=(SimpleNamespace(project_id=PROJECT, runner=runner),),
        ),
    )
    monitored = _MonitoredProductTaskResumeRunner(owner, cast(Any, runner))

    result = await monitored.deliver_resume_request(
        object(),
        TaskKey(project_id=PROJECT, task_id="task.one"),
        object(),
        runtime_id="runtime.one",
        owner_generation=7,
    )

    assert result.status == "DELIVERED"
    assert drained == ["resume", "cancel", "resume-claim"]


async def test_active_resume_cancellation_settles_claim_from_terminal_journals(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    resume_store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    resume_request = register_resume(resume_store)
    cancellation_db = cancellation_store(tmp_path / "cancellations.sqlite")
    started = asyncio.Event()
    gate = ProductProcessUseGate("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)
    key = await submit(env)

    class CancellationAwareAdapter(ScriptedAdapter):
        async def execute(
            self,
            request: Any,
            snapshot: Any,
            attempt: Any,
            *,
            cancellation: asyncio.Event | None = None,
            authorizer: Any = None,
            actions: Any = (),
            action_journal: Any = None,
        ) -> Any:
            assert cancellation is not None
            started.set()
            await cancellation.wait()
            return await super().execute(
                request,
                snapshot,
                attempt,
                cancellation=None,
                authorizer=authorizer,
                actions=actions,
                action_journal=action_journal,
            )

    env.factory_queue.append(
        lambda context: CancellationAwareAdapter(
            context.workspace_resolver, write={"resume.txt": "settled\n"}
        )
    )
    owner = object.__new__(ProductRuntimeOwnerLoop)
    setattr(
        owner,
        "_generation",
        SimpleNamespace(
            resources=SimpleNamespace(task_cancellations=cancellation_db),
            owner_identity=SimpleNamespace(generation=7),
            cancellation=asyncio.Event(),
            bindings=(SimpleNamespace(project_id=PROJECT, runner=env.runner),),
        ),
    )
    monitored = _MonitoredProductTaskResumeRunner(owner, cast(Any, env.runner))
    delivery = asyncio.create_task(
        monitored.deliver_resume_request(
            resume_request,
            key,
            resume_store,
            runtime_id="runtime.one",
            owner_generation=7,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)
    cancellation_request = register_cancellation(cancellation_db)

    result = await asyncio.wait_for(delivery, timeout=5)

    assert cancellation_request.request.task_id == "task.one"
    assert result.status == "DELIVERED"
    assert env.head().task.state == "CANCELLED"
    assert env.head().closure is not None
    assert env.bundle().run.state == "CANCELLED"
    retained = resume_store.get_by_identity(PROJECT, "task.one", "resume.request")
    assert retained is not None
    assert retained.receipt.delivery_state == "DELIVERED"
    assert retained.receipt.latest_claim_event_kind == "DELIVERED"
    claims = resume_store.list_claims(PROJECT, "task.one", "resume.request")
    assert len(claims.items) == 1
    assert claims.items[0].events[-1].outcome == "FORWARD_VISIT"
    settled = await env.runner.complete_drained_resume_claim(
        resume_request,
        key,
        resume_store,
        runtime_id="runtime.one",
        owner_generation=7,
    )
    assert settled.status == "DELIVERED"
    assert settled.claim == claims.items[0]


async def test_closed_admission_defers_cancellation_without_task_writes(tmp_path: Path) -> None:
    env: RunnerEnv = make_env(tmp_path)
    use_inline_store_calls(env)
    await submit(env)
    await env.runner._set_task_state(
        env.head(), "RECOVERING", "Simulate recovery with no unresolved Attempts."
    )
    store = cancellation_store(tmp_path / "cancellations.sqlite")
    request = register_cancellation(store)
    gate = ProductProcessUseGate("7")
    gate.fence_admission("7")
    env.runner = env.new_runner(process_use_gate=gate, process_use_generation="7")
    use_inline_store_calls(env)
    task_revision = env.head().storage_revision
    run_scope = env.head().current_run
    assert run_scope is not None
    stored_before = env.execution_store.get_run_bundle(run_scope)
    assert stored_before is not None
    run_revision = stored_before.storage_revision

    result = await env.runner.cancel_task(request, env.key(), store, owner_generation=7)

    assert result.status == "DEFERRED"
    assert env.head().storage_revision == task_revision
    stored = env.execution_store.get_run_bundle(run_scope)
    assert stored is not None and stored.storage_revision == run_revision
