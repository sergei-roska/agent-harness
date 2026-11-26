"""PRODUCT runner restart recovery and quota wait (M2-03d3b) over real stores and a real git repo.

Every recovery window is reached by killing or interrupting the runner at the named point (a
`ProcessDied` inside the adapter, or a `Crash` right after a durable write), then starting a fresh
runner object over the same stores. No live provider, process or network.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from product_runner_support import (
    PATH,
    PROJECT,
    ScriptedBoundary,
    after_quota_backoff,
    fast_quota_settings,
    later,
    make_env,
    raw_git,
    reading,
    submit,
)
from recovery_support import (
    Crash,
    ProcessDied,
    add_orphan_action,
    arm,
    crash_on,
    invocation_of,
    recording_factory,
    scope_of,
)

from agent_harness.contracts.execution import AttemptReconciliation
from agent_harness.core.product_projection import ProductProjectionIneligible
from agent_harness.core.product_runner_types import (
    ProcessBoundaryContext,
    ProcessBoundaryProofV2,
    ProductRunnerSettings,
    RunnerBlocked,
    RunnerConflict,
    RunnerRefused,
)
from agent_harness.core.workspaces import (
    ProjectRepositorySettings,
    WorkspaceIntegrityError,
    WorkspaceManager,
    WorkspaceSettings,
    workspace_ref,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.state import ProviderInvocationKey

pytestmark = pytest.mark.filterwarnings("ignore")


async def test_recovery_ready_requires_valid_product_workspace_binding(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    env.workspaces = WorkspaceManager(
        env.state_root,
        ProjectRepositorySettings(PROJECT, env.repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace=PROJECT,
    )
    env.runner = env.new_runner(workspaces=env.workspaces)
    assert env.workspaces.has_product_identity_bindings
    await submit(env)
    workspace = env.workspaces.resolve(workspace_ref("task.one"))
    moved = workspace.with_name("workspace.original")
    workspace.rename(moved)
    workspace.mkdir(mode=0o700)
    with pytest.raises(WorkspaceIntegrityError):
        env.workspaces.validate_binding("task.one")
    task_before = env.task_store.get_task(env.key())
    assert task_before is not None
    before_contexts = len(env.contexts)

    def forbidden_factory(_context: Any) -> Any:
        raise AssertionError("recovery must not construct an adapter")

    with pytest.raises(WorkspaceIntegrityError):
        await env.new_runner(workspaces=env.workspaces, adapter_factory=forbidden_factory).recover(
            env.key()
        )

    task_after = env.task_store.get_task(env.key())
    assert task_after == task_before
    assert len(env.contexts) == before_contexts
    assert attempts(env) == []


async def test_recovery_ready_refuses_retargeted_source_git_locator(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    repository = tmp_path / "separate-repository"
    git_dir = tmp_path / "separate-repository-metadata"
    repository.mkdir()
    raw_git(
        tmp_path,
        "init",
        "-q",
        "-b",
        "main",
        "--separate-git-dir",
        str(git_dir),
        str(repository),
    )
    (repository / "README.md").write_text("separate metadata\n")
    raw_git(repository, "add", "README.md")
    raw_git(repository, "commit", "-q", "-m", "initial")
    env.repository = repository
    env.workspaces = WorkspaceManager(
        env.state_root,
        ProjectRepositorySettings(PROJECT, repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace=PROJECT,
    )
    env.runner = env.new_runner(workspaces=env.workspaces)
    await submit(env)
    assert env.workspaces.validate_binding("task.one").repository_git_dir == git_dir

    other_git_dir = tmp_path / "other-git-metadata"
    raw_git(tmp_path, "init", "-q", "--bare", str(other_git_dir))
    (repository / ".git").write_text(f"gitdir: {other_git_dir}\n")
    task_before = env.task_store.get_task(env.key())
    assert task_before is not None
    before_contexts = len(env.contexts)

    def forbidden_factory(_context: Any) -> Any:
        raise AssertionError("recovery must not construct an adapter")

    with pytest.raises(WorkspaceIntegrityError):
        await env.new_runner(workspaces=env.workspaces, adapter_factory=forbidden_factory).recover(
            env.key()
        )

    task_after = env.task_store.get_task(env.key())
    assert task_after == task_before
    assert len(env.contexts) == before_contexts
    assert attempts(env) == []


def attempts(env: Any) -> list[tuple[str, str]]:
    return [(a.attempt_id, a.outcome) for a in env.bundle().attempts]


def run_revision(env: Any) -> int:
    stored = env.execution_store.get_run_bundle(scope_of())
    assert stored is not None
    return int(stored.storage_revision)


def result_of(env: Any, attempt_id: str) -> Any:
    invocation = invocation_of(env, attempt_id)
    assert invocation is not None and invocation.receipt is not None
    result = invocation.receipt.response.exchange.result
    assert result is not None
    return result


# ---- 1. an Attempt that never reached DISPATCHED ------------------------------------------


async def test_an_attempt_without_an_invocation_is_retired_as_not_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # limits: one model turn, so a retired Attempt that counted as a turn would end the Step
    env = make_env(tmp_path, limits=(3, 4, 1))
    log: list[str] = []
    runner = env.new_runner(adapter_factory=recording_factory(log), process_boundary=None)
    await submit(env)
    crash_on(monkeypatch, env.invocation_store, "register_invocation")
    with pytest.raises(Crash):
        await runner.run(env.key())
    assert attempts(env) == [("attempt.1.1", "PENDING")]
    assert invocation_of(env, "attempt.1.1") is None and log == []
    outcome = await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert attempts(env) == [("attempt.1.1", "FAILED"), ("attempt.1.2", "SUCCEEDED")]
    assert env.bundle().attempts[0].reconciliation is None
    result = result_of(env, "attempt.1.1")
    assert result.error.kind == "NOT_STARTED" and result.effects == "NONE"
    assert result.started_at is None and result.process_terminated is True
    assert log == ["attempt.1.2"]  # the retired Attempt never executed


async def test_recovery_only_allows_safe_missing_invocation_then_run_retires_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=(3, 4, 1))
    log: list[str] = []
    await submit(env)
    runner = env.new_runner(adapter_factory=recording_factory(log))
    crash_on(monkeypatch, env.invocation_store, "register_invocation")
    with pytest.raises(Crash):
        await runner.run(env.key())
    factory_calls = len(env.contexts)

    def forbidden_factory(context: Any) -> Any:
        raise AssertionError("recovery-only must not construct an adapter")

    task_before = env.task_store.get_task(env.key())
    assert task_before is not None
    state_before = task_before.task.state
    recovery = await env.new_runner(adapter_factory=forbidden_factory).recover(env.key())
    assert recovery.status == "READY" and recovery.task_state == "RUNNING"
    task_after = env.task_store.get_task(env.key())
    assert task_after is not None and task_after.task.state == state_before
    assert log == []
    assert len(env.contexts) == factory_calls
    assert attempts(env) == [("attempt.1.1", "PENDING")]
    assert invocation_of(env, "attempt.1.1") is None
    outcome = await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert result_of(env, "attempt.1.1").error.kind == "NOT_STARTED"
    assert log == ["attempt.1.2"]


async def test_a_planned_invocation_is_retired_as_not_started_and_the_profile_is_not_blamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=(3, 4, 1))
    log: list[str] = []
    runner = env.new_runner(adapter_factory=recording_factory(log))
    await submit(env)
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched", after=False)
    with pytest.raises(Crash):
        await runner.run(env.key())
    planned = invocation_of(env, "attempt.1.1")
    assert planned.phase == "PLANNED" and log == []
    observed_before = len(env.observer.calls)
    outcome = await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert attempts(env) == [("attempt.1.1", "FAILED"), ("attempt.1.2", "SUCCEEDED")]
    assert result_of(env, "attempt.1.1").error.kind == "NOT_STARTED"
    assert log == ["attempt.1.2"]
    # same profile again: the retired Attempt did not exclude it, one observation, no switch
    assert [s.agent_id for s in env.bundle().steps] == ["agent.alpha"]
    assert env.observer.calls[observed_before:] == ["profile.alpha"]
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


async def test_a_crash_between_the_dispatch_marker_and_the_not_started_record_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one retirement window that ends elsewhere: it looks like a real dispatch."""
    env = make_env(tmp_path)
    log: list[str] = []
    boundary = ScriptedBoundary()
    await submit(env)
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched")
    with pytest.raises(Crash):
        await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    # the retirement starts and is interrupted right after its own dispatch marker
    crash_on(monkeypatch, env.invocation_store, "record_response")
    with pytest.raises(Crash):
        await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert invocation_of(env, "attempt.1.1").phase == "DISPATCHED"
    outcome = await env.new_runner(
        adapter_factory=recording_factory(log), process_boundary=boundary
    ).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    first = env.bundle().attempts[0]
    assert first.outcome == "FAILED" and first.reconciliation is not None
    assert first.reconciliation.actor_kind == "RUNNER"
    assert log == ["attempt.1.2"]  # attempt.1.1 was never executed and never re-dispatched
    assert boundary.calls == ["profile.alpha"]


# ---- 2. DISPATCHED without a receipt ------------------------------------------------------


async def killed_attempt(env: Any, **options: Any) -> None:
    """Attempt 1 is dispatched, journals its approvals, then the process dies."""
    await submit(env)
    env.factory_queue.append(
        env.scripted(crash_after_approvals=True, crash_with=ProcessDied(), **options)
    )
    with pytest.raises(ProcessDied):
        await env.runner.run(env.key())
    assert invocation_of(env, "attempt.1.1").phase == "DISPATCHED"
    assert attempts(env) == [("attempt.1.1", "PENDING")]


async def test_a_dispatched_attempt_is_reconciled_by_the_runner_after_the_boundary_is_proven(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))  # declined: never authorized
    workspace = env.workspaces.resolve(workspace_ref("task.one"))
    (workspace / "partial.txt").write_text("left by the dead process\n")
    boundary = ScriptedBoundary()
    log: list[str] = []
    runner = env.new_runner(adapter_factory=recording_factory(log), process_boundary=boundary)
    outcome = await runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert boundary.calls == ["profile.alpha"]
    assert attempts(env) == [("attempt.1.1", "FAILED"), ("attempt.1.2", "SUCCEEDED")]
    record = env.bundle().attempts[0].reconciliation
    assert isinstance(record, AttemptReconciliation) and record.actor_kind == "RUNNER"
    assert record.effects == "UNKNOWN" and record.confining_rules == ()
    # the journal row missing from the Run was copied with outcome UNKNOWN
    actions = [a for a in env.bundle().actions if a.intent.attempt_id == "attempt.1.1"]
    assert [(a.intent.target, a.outcome, a.finished_at) for a in actions] == [
        ("make test", "UNKNOWN", None)
    ]
    # the workspace was checkpoint-committed before the record pinned its head
    assert raw_git(env.repository, "show", f"{record.workspace_commit_id}:partial.txt") != ""
    assert log == ["attempt.1.2"]  # the dispatched invocation was never re-dispatched
    assert invocation_of(env, "attempt.1.1").phase == "DISPATCHED"
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


async def test_the_unknown_close_and_the_journal_rows_are_one_bundle_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    crash_on(
        monkeypatch,
        env.execution_store,
        "write_run_bundle",
        after=True,
        when=lambda request: any(a.outcome == "UNKNOWN" for a in request.bundle.attempts),
    )
    runner = env.new_runner(
        adapter_factory=recording_factory([]), process_boundary=ScriptedBoundary()
    )
    with pytest.raises(Crash):
        await runner.run(env.key())
    # durable: the Attempt is UNKNOWN and its journal row is in the Run, in that one write
    assert attempts(env) == [("attempt.1.1", "UNKNOWN")]
    assert [
        (a.outcome, a.updated_at <= env.bundle().attempts[0].updated_at)
        for a in env.bundle().actions
    ] == [("UNKNOWN", True)]
    assert env.head().task.state == "RUNNING"  # the Task write had not happened yet
    outcome = await env.new_runner(
        adapter_factory=recording_factory([]), process_boundary=ScriptedBoundary()
    ).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"


async def test_an_authorized_action_with_an_unknown_outcome_needs_the_user(
    tmp_path: Path,
) -> None:
    from agent_harness.providers import ActionPolicyDecision

    async def allow(intent: Any) -> Any:
        return ActionPolicyDecision(allowed=True, reason="ok")

    env = make_env(tmp_path, authorizer=allow)
    await killed_attempt(env, approvals=("make test",))
    boundary = ScriptedBoundary()
    log: list[str] = []
    runner = env.new_runner(
        adapter_factory=recording_factory(log), process_boundary=boundary, authorizer=allow
    )
    outcome = await runner.run(env.key())
    assert outcome.status == "RECOVERING" and "user must reconcile" in outcome.detail
    assert env.head().task.state == "RECOVERING"
    assert attempts(env) == [("attempt.1.1", "UNKNOWN")]
    assert env.bundle().attempts[0].reconciliation is None
    recovery = await runner.recover(env.key())
    assert recovery.status == "RECOVERING"
    assert recovery.process_boundary == "PROVEN_EMPTY"
    # repeating changes nothing and dispatches nothing
    revision = run_revision(env)
    again = await runner.run(env.key())
    assert again.status == "RECOVERING"
    assert run_revision(env) == revision
    assert log == []
    with pytest.raises(ProductProjectionIneligible, match="user must reconcile"):
        await runner.reconcile_attempt(
            env.key(), "attempt.1.1", actor_kind="RUNNER", actor_id="runner", reason="crash"
        )
    await runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="USER", actor_id="user.owner", reason="checked"
    )
    assert env.head().task.state == "RECOVERING"
    resumed = await runner.run(env.key())
    assert resumed.status == "WAITING_FOR_APPROVAL"
    assert env.bundle().attempts[0].reconciliation.actor_kind == "USER"
    assert log == ["attempt.1.2"]


async def test_recovery_marks_missing_process_boundary_unproven(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env)
    recovery = await env.new_runner(process_boundary=None).recover(env.key())
    assert recovery.status == "RECOVERING"
    assert recovery.process_boundary == "UNPROVEN"


async def test_a_crash_between_the_user_reconciliation_and_the_resume_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env)
    log: list[str] = []
    runner = env.new_runner(adapter_factory=recording_factory(log))  # no boundary configured
    outcome = await runner.run(env.key())
    assert outcome.status == "RECOVERING" and "no process boundary" in outcome.detail
    await runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="USER", actor_id="user.owner", reason="checked"
    )
    crash_on(
        monkeypatch,
        env.task_store,
        "write_task",
        after=True,
        when=lambda request: request.task.state == "RUNNING",
    )
    with pytest.raises(Crash):
        await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert env.head().task.state == "RUNNING"
    outcome = await env.new_runner(adapter_factory=recording_factory(log)).run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL" and log == ["attempt.1.2"]


async def test_cancellation_drains_a_checkpoint_thread_before_releasing_runner_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    started = threading.Event()
    release = threading.Event()
    checkpoint = env.workspaces.checkpoint

    def blocked_checkpoint(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert release.wait(5)
        return checkpoint(*args, **kwargs)

    monkeypatch.setattr(env.workspaces, "checkpoint", blocked_checkpoint)
    active = asyncio.create_task(env.runner.run(env.key()))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        active.cancel()
        await asyncio.sleep(0.05)
        active.cancel()
        await asyncio.sleep(0.05)
        from agent_harness.core.product_runner_types import RunnerBusy

        with pytest.raises(RunnerBusy):
            with env.runner._lock(env.key()):
                pass
        assert not active.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await active
    assert active.cancelled()
    assert env.bundle().attempts[0].outcome == "PENDING"


async def test_manual_reconciliation_requires_a_configured_empty_boundary(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    boundary = ScriptedBoundary([False, RuntimeError("profile lock is busy"), True])
    runner = env.new_runner(process_boundary=boundary)
    before = (run_revision(env), env.head().storage_revision)
    for _ in range(2):
        with pytest.raises(RunnerBlocked, match="not proven empty"):
            await runner.reconcile_attempt(
                env.key(),
                "attempt.1.1",
                actor_kind="USER",
                actor_id="user.owner",
                reason="checked",
            )
        assert (run_revision(env), env.head().storage_revision) == before
        assert env.bundle().attempts[0].reconciliation is None
    projection = await runner.reconcile_attempt(
        env.key(), "attempt.1.1", actor_kind="USER", actor_id="user.owner", reason="checked"
    )
    assert projection.status == "RECONCILED"
    assert boundary.calls == ["profile.alpha"] * 3


async def test_typed_boundary_proves_crash_recovery_and_uses_full_invocation_key(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env)
    context = ProcessBoundaryContext("runtime.test", 1, "a" * 64)
    requests = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        requests.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "a" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    legacy = ScriptedBoundary([False])
    runner = env.new_runner(
        process_boundary=legacy,
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
    )
    recovered = await runner.recover(env.key())

    assert recovered.status == "READY"
    assert len(requests) == 1
    assert requests[0].context == context
    assert requests[0].provider_id == FakeProviderAdapter.identity.provider_id
    assert requests[0].profile_id == "profile.alpha"
    assert requests[0].invocation_key == invocation_of(env, "attempt.1.1").key
    assert legacy.calls == []


async def test_typed_boundary_explicit_reconcile_is_authoritative_on_bad_request_echo(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    context = ProcessBoundaryContext("runtime.test", 1, "b" * 64)
    legacy = ScriptedBoundary([True])
    requests = []

    async def mismatched_boundary(request: Any) -> ProcessBoundaryProofV2:
        requests.append(request)
        key = request.invocation_key
        wrong_key = ProviderInvocationKey(
            scope=key.scope,
            attempt_id=key.attempt_id,
            request_id=key.request_id + ".changed",
        )
        wrong_request = type(request)(
            context=request.context,
            provider_id=request.provider_id,
            profile_id=request.profile_id,
            invocation_key=wrong_key,
        )
        return ProcessBoundaryProofV2(
            request=wrong_request,
            process_use_id="codex.process-use.p" + "b" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary=legacy,
        process_boundary_v2=mismatched_boundary,
        process_boundary_context=context,
    )
    before = (run_revision(env), env.head().storage_revision)
    with pytest.raises(RunnerBlocked, match="Attempt process boundary"):
        await runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )

    assert len(requests) == 1
    assert legacy.calls == []
    assert (run_revision(env), env.head().storage_revision) == before
    assert env.bundle().attempts[0].reconciliation is None


async def test_typed_boundary_explicit_reconcile_accepts_exact_proof(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    context = ProcessBoundaryContext("runtime.test", 1, "e" * 64)
    requests = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        requests.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "e" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    legacy = ScriptedBoundary([False])
    runner = env.new_runner(
        process_boundary=legacy,
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
    )
    projection = await runner.reconcile_attempt(
        env.key(),
        "attempt.1.1",
        actor_kind="USER",
        actor_id="user.owner",
        reason="checked",
    )

    assert projection.status == "RECONCILED"
    assert len(requests) == 1
    assert requests[0].invocation_key == invocation_of(env, "attempt.1.1").key
    assert legacy.calls == []
    assert env.bundle().attempts[0].reconciliation is not None


@pytest.mark.parametrize("entry_point", ["run", "recover"])
async def test_typed_recovery_uses_generation_lease_admission(
    tmp_path: Path, entry_point: str
) -> None:
    import asyncio

    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "f" * 64)
    observed: list[asyncio.Task[Any] | None] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        owner = asyncio.current_task()
        assert gate._active_lease is not None
        assert gate._active_lease._owner_task is owner
        assert gate._admission_lease is None
        assert gate._admission_task is None
        observed.append(owner)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "f" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    if entry_point == "run":
        env.factory_queue.append(env.fake())
        await runner.run(env.key())
    else:
        await runner.recover(env.key())

    assert observed
    assert gate._active_lease is None
    assert gate._admission_lease is None


@pytest.mark.asyncio
async def test_typed_proof_consumer_runs_under_admission_before_recovery_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "c" * 64)
    events: list[str] = []
    requests: list[Any] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        assert gate._active_lease is not None
        assert gate._admission_lease is None
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "c" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    async def consume(request: Any, proof: ProcessBoundaryProofV2) -> bool:
        assert gate._active_lease is not None
        assert gate._admission_lease is gate._active_lease
        assert gate._admission_task is asyncio.current_task()
        assert proof.request == request
        requests.append(request)
        events.append("consume")
        return True

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_boundary_proof_consumer_v2=consume,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    original_write_bundle = runner._write_bundle

    async def write_bundle(*args: Any, **kwargs: Any) -> Any:
        events.append("write")
        return await original_write_bundle(*args, **kwargs)

    monkeypatch.setattr(runner, "_write_bundle", write_bundle)
    recovered = await runner.recover(env.key())

    assert recovered.status == "READY"
    assert len(requests) == 1
    assert requests[0].invocation_key == invocation_of(env, "attempt.1.1").key
    assert events[0] == "consume"
    assert "write" in events[1:]
    assert gate._active_lease is None
    assert gate._admission_lease is None


async def test_typed_proof_consumer_requires_typed_boundary_and_generation_gate(
    tmp_path: Path,
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "a" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    async def consume(_request: Any, _proof: ProcessBoundaryProofV2) -> bool:
        return True

    with pytest.raises(RunnerRefused, match="requires a typed process boundary"):
        env.new_runner(process_boundary_proof_consumer_v2=consume)

    with pytest.raises(RunnerRefused, match="requires a generation process-use lease"):
        env.new_runner(
            process_boundary_v2=typed_boundary,
            process_boundary_context=ProcessBoundaryContext("runtime.test", 1, "a" * 64),
            process_boundary_proof_consumer_v2=consume,
        )

    env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=ProcessBoundaryContext("runtime.test", 1, "a" * 64),
        process_boundary_proof_consumer_v2=consume,
        process_use_gate=ProductProcessUseGate("generation.test"),
        process_use_generation="generation.test",
    )


@pytest.mark.asyncio
async def test_typed_proof_consumer_refusal_leaves_recovery_unchanged(
    tmp_path: Path,
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "d" * 64)
    before = (run_revision(env), env.head().storage_revision)
    consume_calls: list[Any] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "d" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    async def refuse(request: Any, proof: ProcessBoundaryProofV2) -> bool:
        assert gate._admission_lease is gate._active_lease
        consume_calls.append((request, proof))
        return False

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_boundary_proof_consumer_v2=refuse,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    recovered = await runner.recover(env.key())

    assert recovered.status == "RECOVERING"
    assert len(consume_calls) == 1
    assert (run_revision(env), env.head().storage_revision) == before
    assert env.bundle().attempts[0].reconciliation is None
    assert gate._active_lease is None
    assert gate._admission_lease is None


@pytest.mark.asyncio
async def test_stop_admission_closure_prevents_typed_proof_consumption(
    tmp_path: Path,
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "e" * 64)
    before = (run_revision(env), env.head().storage_revision)
    consume_calls: list[Any] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        await gate.close_admission("generation.test")
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "e" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    async def consume(request: Any, proof: ProcessBoundaryProofV2) -> bool:
        consume_calls.append((request, proof))
        return True

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_boundary_proof_consumer_v2=consume,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    recovered = await runner.recover(env.key())

    assert recovered.status == "RECOVERING"
    assert consume_calls == []
    assert (run_revision(env), env.head().storage_revision) == before
    assert env.bundle().attempts[0].reconciliation is None
    assert gate._active_lease is None
    assert gate._admission_lease is None


@pytest.mark.asyncio
async def test_explicit_reconcile_consumes_typed_proof_under_admission(
    tmp_path: Path,
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "b" * 64)
    consumed: list[tuple[Any, Any]] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        assert gate._admission_lease is None
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "b" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    async def consume(request: Any, proof: ProcessBoundaryProofV2) -> bool:
        assert gate._active_lease is not None
        assert gate._admission_lease is gate._active_lease
        assert gate._admission_task is asyncio.current_task()
        consumed.append((request, proof))
        return True

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_boundary_proof_consumer_v2=consume,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    projection = await runner.reconcile_attempt(
        env.key(),
        "attempt.1.1",
        actor_kind="USER",
        actor_id="user.owner",
        reason="checked",
    )

    assert projection.status == "RECONCILED"
    assert len(consumed) == 1
    assert consumed[0][0].invocation_key == invocation_of(env, "attempt.1.1").key
    assert consumed[0][1].request == consumed[0][0]
    assert gate._active_lease is None
    assert gate._admission_lease is None


async def test_due_quota_recovery_passes_lease_through_typed_proof_consumption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from datetime import timedelta

    from agent_harness.core.product_runner_waits import QuotaWait
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "a" * 64)
    observed: list[asyncio.Task[Any] | None] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        owner = asyncio.current_task()
        assert gate._active_lease is not None
        assert gate._active_lease._owner_task is owner
        assert gate._admission_lease is None
        observed.append(owner)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "a" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    env.factory_queue.append(env.fake())
    now = datetime.now(UTC)
    await runner._set_task_state(
        env.head(), "WAITING_FOR_QUOTA", "fixture due visit", scope=env.bundle().run.scope
    )
    runner._waits.record(
        QuotaWait(
            project_id=env.key().project_id,
            task_id=env.key().task_id,
            reset_hint=None,
            next_check_at=now - timedelta(seconds=1),
            observed_at=now,
        )
    )
    original_write_bundle = runner._write_bundle
    admitted_writes = 0

    async def check_admitted_write(*args: Any, **kwargs: Any) -> Any:
        nonlocal admitted_writes
        target = args[2]
        if any(item.outcome == "UNKNOWN" for item in target.attempts):
            assert gate._admission_lease is gate._active_lease
            assert gate._admission_task is asyncio.current_task()
            admitted_writes += 1
        return await original_write_bundle(*args, **kwargs)

    monkeypatch.setattr(runner, "_write_bundle", check_admitted_write)
    outcome = await runner.visit_due_quota_wait(env.key())

    assert outcome is not None and outcome.status == "WAITING_FOR_APPROVAL"
    assert observed
    assert admitted_writes == 1
    assert gate._active_lease is None


async def test_typed_reconcile_admission_wins_before_stop_and_finishes_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "7" * 64)
    proof_started = asyncio.Event()
    write_started = asyncio.Event()
    release_write = asyncio.Event()

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        owner = asyncio.current_task()
        assert gate._active_lease is not None
        assert gate._active_lease._owner_task is owner
        proof_started.set()
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "7" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    original_reconcile = runner._reconcile_locked

    async def blocked_write(*args: Any, **kwargs: Any) -> Any:
        owner = asyncio.current_task()
        assert gate._active_lease is not None
        assert gate._admission_lease is gate._active_lease
        assert gate._admission_task is owner
        write_started.set()
        await release_write.wait()
        return await original_reconcile(*args, **kwargs)

    monkeypatch.setattr(runner, "_reconcile_locked", blocked_write)
    before = (run_revision(env), env.head().storage_revision)
    reconcile = asyncio.create_task(
        runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )
    )
    await asyncio.wait_for(proof_started.wait(), timeout=1)
    await asyncio.wait_for(write_started.wait(), timeout=1)
    stop = asyncio.create_task(gate.close_admission("generation.test"))
    for _ in range(100):
        if gate.admission_closed:
            break
        await asyncio.sleep(0)
    assert gate.admission_closed
    assert not stop.done()
    release_write.set()

    projection = await reconcile
    await stop
    assert projection.status == "RECONCILED"
    assert gate._active_lease is None
    assert (run_revision(env), env.head().storage_revision) != before
    assert gate.admission_closed


async def test_stop_closing_during_typed_resolution_discards_proof_before_writes(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "8" * 64)
    proof_started = asyncio.Event()
    release_proof = asyncio.Event()

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        proof_started.set()
        await release_proof.wait()
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "8" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    before = (run_revision(env), env.head().storage_revision)
    reconcile = asyncio.create_task(
        runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )
    )
    await asyncio.wait_for(proof_started.wait(), timeout=1)
    await gate.close_admission("generation.test")
    release_proof.set()

    with pytest.raises(RunnerBlocked, match="admission closed"):
        await reconcile
    assert gate._active_lease is None
    assert (run_revision(env), env.head().storage_revision) == before
    assert env.bundle().attempts[0].reconciliation is None


async def test_closed_admission_refuses_recovery_and_reconcile_before_proof_or_writes(
    tmp_path: Path,
) -> None:
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env)
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "9" * 64)
    calls: list[Any] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        calls.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "9" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    await gate.close_admission("generation.test")
    before = (run_revision(env), env.head().storage_revision)

    recovery = await runner.recover(env.key())
    assert recovery.status == "RECOVERING"
    assert "admission is closed" in recovery.detail
    with pytest.raises(RunnerBlocked, match="admission is closed"):
        await runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )

    assert calls == []
    assert (run_revision(env), env.head().storage_revision) == before


async def test_run_recovery_finishes_admitted_writes_before_propagating_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_harness.core.product_runner_types import RunnerBusy
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "b" * 64)

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "b" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    started = threading.Event()
    release = threading.Event()
    write_run_bundle = env.execution_store.write_run_bundle

    def blocked_write(request: Any) -> Any:
        started.set()
        assert release.wait(5)
        return write_run_bundle(request)

    monkeypatch.setattr(env.execution_store, "write_run_bundle", blocked_write)
    owner = asyncio.create_task(runner.run(env.key()))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        owner.cancel()
        await asyncio.sleep(0.05)
        owner.cancel()
        await asyncio.sleep(0.05)
        assert not owner.done()
        assert gate._active_lease is not None
        assert gate._active_lease._owner_task is owner
        assert gate._admission_lease is gate._active_lease
        assert gate._admission_task is owner
        with pytest.raises(RunnerBusy):
            with runner._lock(env.key()):
                pass
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await owner
    assert gate._active_lease is None
    assert gate._admission_lease is None
    assert env.bundle().attempts[0].outcome == "FAILED"
    assert env.bundle().actions[0].outcome == "UNKNOWN"
    assert env.head().task.state == "RECOVERING"


async def test_explicit_reconcile_finishes_admitted_writes_before_propagating_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_harness.core.product_runner_types import RunnerBusy
    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "c" * 64)

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "c" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    started = threading.Event()
    release = threading.Event()
    checkpoint = env.workspaces.checkpoint

    def blocked_checkpoint(*args: Any, **kwargs: Any) -> Any:
        started.set()
        assert release.wait(5)
        return checkpoint(*args, **kwargs)

    monkeypatch.setattr(env.workspaces, "checkpoint", blocked_checkpoint)
    owner = asyncio.create_task(
        runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )
    )
    try:
        assert await asyncio.to_thread(started.wait, 3)
        owner.cancel()
        await asyncio.sleep(0.05)
        assert not owner.done()
        assert gate._active_lease is not None
        assert gate._active_lease._owner_task is owner
        assert gate._admission_lease is gate._active_lease
        assert gate._admission_task is owner
        with pytest.raises(RunnerBusy):
            with runner._lock(env.key()):
                pass
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await owner
    assert gate._active_lease is None
    assert gate._admission_lease is None
    assert env.bundle().attempts[0].reconciliation is not None


async def test_write_failure_during_deferred_cancellation_is_propagated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate

    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    gate = ProductProcessUseGate("generation.test")
    context = ProcessBoundaryContext("runtime.test", 1, "d" * 64)

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "d" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
        process_use_gate=gate,
        process_use_generation="generation.test",
    )
    started = threading.Event()
    release = threading.Event()

    def failing_write(_request: Any) -> Any:
        started.set()
        assert release.wait(5)
        raise RuntimeError("write failed")

    monkeypatch.setattr(env.execution_store, "write_run_bundle", failing_write)
    owner = asyncio.create_task(runner.run(env.key()))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        owner.cancel()
        await asyncio.sleep(0.05)
        assert not owner.done()
    finally:
        release.set()

    with pytest.raises(RuntimeError, match="write failed"):
        await owner
    assert gate._active_lease is None
    assert gate._admission_lease is None
    assert gate._active_lease is None


async def test_typed_boundary_missing_invocation_fails_before_explicit_reconcile_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    context = ProcessBoundaryContext("runtime.test", 1, "c" * 64)
    legacy = ScriptedBoundary([True])
    calls: list[Any] = []

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        calls.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "c" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary=legacy,
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
    )
    monkeypatch.setattr(runner._invocations, "get_invocation_for_attempt", lambda *_args: None)
    before = (run_revision(env), env.head().storage_revision)
    with pytest.raises(RunnerBlocked, match="Attempt process boundary"):
        await runner.reconcile_attempt(
            env.key(),
            "attempt.1.1",
            actor_kind="USER",
            actor_id="user.owner",
            reason="checked",
        )
    assert calls == [] and legacy.calls == []
    assert (run_revision(env), env.head().storage_revision) == before


async def test_typed_empty_boundary_does_not_resolve_unknown_authorized_action(
    tmp_path: Path,
) -> None:
    from agent_harness.providers import ActionPolicyDecision

    async def allow(_intent: Any) -> Any:
        return ActionPolicyDecision(allowed=True, reason="authorized")

    env = make_env(tmp_path, authorizer=allow)
    await killed_attempt(env, approvals=("make test",))
    context = ProcessBoundaryContext("runtime.test", 1, "d" * 64)

    async def typed_boundary(request: Any) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="codex.process-use.p" + "d" * 32,
            unit_name="agent-harness-profile-alpha-attempt.scope",
            empty=True,
        )

    runner = env.new_runner(
        process_boundary_v2=typed_boundary,
        process_boundary_context=context,
    )
    outcome = await runner.recover(env.key())

    assert outcome.status == "RECOVERING"
    assert outcome.process_boundary == "PROVEN_EMPTY"
    assert env.head().task.state == "RECOVERING"
    assert env.bundle().attempts[0].reconciliation is None


async def test_without_a_proven_boundary_nothing_is_written_and_nothing_is_dispatched(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env, approvals=("make test",))
    before = (
        run_revision(env),
        env.head().storage_revision,
    )
    boundary = ScriptedBoundary([False, RuntimeError("launcher down"), True])
    log: list[str] = []
    runner = env.new_runner(adapter_factory=recording_factory(log), process_boundary=boundary)
    for _ in range(2):  # a busy lock, then a launcher failure: both mean "not proven"
        outcome = await runner.run(env.key())
        assert outcome.status == "RECOVERING" and "not proven empty" in outcome.detail
        after = (
            run_revision(env),
            env.head().storage_revision,
        )
        assert after == before and env.head().task.state == "RUNNING" and log == []
    outcome = await runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL" and log == ["attempt.1.2"]
    assert boundary.calls == ["profile.alpha"] * 3


async def test_an_unsettled_receipt_is_reconciled_once_the_boundary_is_proven(
    tmp_path: Path,
) -> None:
    from product_runner_support import NotStartedError

    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.scripted(raise_error=NotStartedError(contained=False)))
    parked = await env.runner.run(env.key())
    assert parked.status == "RECOVERING" and env.head().task.state == "RECOVERING"
    log: list[str] = []
    runner = env.new_runner(
        adapter_factory=recording_factory(log), process_boundary=ScriptedBoundary()
    )
    outcome = await runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL" and log == ["attempt.1.2"]
    first = env.bundle().attempts[0]
    assert first.reconciliation is not None and first.reconciliation.actor_kind == "RUNNER"
    assert result_of(env, "attempt.1.1").error.kind == "NOT_STARTED"


async def test_an_unsettled_receipt_waits_for_boundary_before_any_projection_or_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(
        env.scripted(
            process_terminated=False,
            write={"unfinished.txt": "provider work"},
            approvals=("make test",),
        )
    )
    crash_on(monkeypatch, env.invocation_store, "record_response", after=True)
    with pytest.raises(Crash):
        await env.runner.run(env.key())
    assert invocation_of(env, "attempt.1.1").receipt is not None
    before_run_revision = run_revision(env)
    before_task_revision = env.head().storage_revision
    workspace = env.workspaces.resolve(workspace_ref("task.one"))
    before_files = {path.name: path.read_bytes() for path in workspace.iterdir() if path.is_file()}
    checkpoints: list[tuple[Any, ...]] = []
    checkpoint = env.workspaces.checkpoint

    def recording_checkpoint(*args: Any, **kwargs: Any) -> Any:
        checkpoints.append(args)
        return checkpoint(*args, **kwargs)

    monkeypatch.setattr(env.workspaces, "checkpoint", recording_checkpoint)
    boundary = ScriptedBoundary([False, RuntimeError("profile lock is busy"), True])
    runner = env.new_runner(process_boundary=boundary)
    for _ in range(2):
        blocked = await runner.run(env.key())
        assert blocked.status == "RECOVERING"
        assert run_revision(env) == before_run_revision
        assert env.head().storage_revision == before_task_revision
        assert attempts(env) == [("attempt.1.1", "PENDING")]
        assert checkpoints == []
        assert {
            path.name: path.read_bytes() for path in workspace.iterdir() if path.is_file()
        } == before_files

    writes: list[Any] = []
    write_run_bundle = env.execution_store.write_run_bundle

    def recording_write(request: Any) -> Any:
        writes.append(request.bundle)
        return write_run_bundle(request)

    monkeypatch.setattr(env.execution_store, "write_run_bundle", recording_write)
    env.factory_queue.append(env.fake("SUCCESS"))
    converged = await runner.run(env.key())
    assert converged.status == "WAITING_FOR_APPROVAL"
    recovered = next(bundle for bundle in writes if bundle.attempts[0].outcome == "UNKNOWN")
    action = next(item for item in recovered.actions if item.intent.attempt_id == "attempt.1.1")
    assert action.outcome == "UNKNOWN"
    assert checkpoints[0] == ("task.one", "Checkpoint after crash attempt.1.1")
    assert boundary.calls == ["profile.alpha"] * 3


# ---- 3. a Run action without a journal row ------------------------------------------------


async def test_a_bundle_action_without_a_journal_row_blocks_a_dispatched_attempt(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path)
    await killed_attempt(env)
    add_orphan_action(env)
    boundary = ScriptedBoundary()
    runner = env.new_runner(adapter_factory=recording_factory([]), process_boundary=boundary)
    for _ in range(2):  # the block is stable: nothing resolves it automatically
        with pytest.raises(RunnerConflict, match="no journal row"):
            await runner.run(env.key())
    assert attempts(env) == [("attempt.1.1", "PENDING")]
    assert env.bundle().attempts[0].reconciliation is None
    assert env.head().task.state == "RUNNING"


async def test_a_bundle_action_without_a_journal_row_blocks_a_planned_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched")
    with pytest.raises(Crash):
        await env.new_runner(adapter_factory=recording_factory([])).run(env.key())
    add_orphan_action(env)
    with pytest.raises(RunnerConflict, match="no journal row"):
        await env.new_runner(adapter_factory=recording_factory([])).run(env.key())
    assert invocation_of(env, "attempt.1.1").phase == "PLANNED"


async def test_a_bundle_action_without_a_journal_row_blocks_a_received_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await submit(env)
    env.factory_queue.append(env.fake("SUCCESS"))
    crash_on(monkeypatch, env.workspaces, "checkpoint")
    with pytest.raises(Crash):
        await env.runner.run(env.key())
    assert invocation_of(env, "attempt.1.1").phase == "RECEIVED"
    add_orphan_action(env)
    with pytest.raises(RunnerConflict, match="no journal row"):
        await env.new_runner(adapter_factory=recording_factory([])).run(env.key())
    assert attempts(env) == [("attempt.1.1", "PENDING")]


# ---- 6. idempotency: a crash after every durable write converges --------------------------

# Durable writes before the adapter dies (Step, Attempt, register, dispatch marker) and during
# the recovery that follows; measured by `test_the_crash_matrix_covers_every_write`.
FIRST_RUN_WRITES = 4
RECOVERY_WRITES = 15
# Recovery write 9 is the dispatch marker of the recovery's own Attempt (see finish_and_check).
TWICE_INTERRUPTED = frozenset({9})


async def finish_and_check(
    env: Any, log: list[str], runner: Any, *, interrupted_twice: bool = False
) -> None:
    """Complete the Task from whatever the crash left, then check the converged state.

    `interrupted_twice` names the one window that legitimately ends elsewhere: the recovery's
    own Attempt was dispatched and then lost, so a second provider-class failure in one Step
    ends the Step, the Run and the Task FAILED (the bounded-retry rule), never a third turn.
    """
    for _ in range(4):
        try:
            outcome = await runner.run(env.key())
        except (Crash, ProcessDied):  # a window that was not reached before the crash
            runner = env.new_runner(
                adapter_factory=recording_factory(log, ("attempt.1.1",)),
                process_boundary=ScriptedBoundary(),
            )
            continue
        break
    else:  # pragma: no cover
        raise AssertionError("the runner did not converge")
    bundle = env.bundle()
    # an invocation that reached DISPATCHED is never dispatched twice
    assert len(log) == len(set(log))
    if interrupted_twice:
        assert outcome.status == "CLOSED" and outcome.task_state == "FAILED"
        assert [a.outcome for a in bundle.attempts] == ["FAILED", "FAILED"]
        assert all(
            a.reconciliation is not None and a.reconciliation.actor_kind == "RUNNER"
            for a in bundle.attempts
        )
        assert bundle.run.state == "FAILED" and len(bundle.attempts) == 2
        return
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert all(a.outcome in {"FAILED", "SUCCEEDED"} for a in bundle.attempts)
    assert bundle.attempts[-1].outcome == "SUCCEEDED"
    first = bundle.attempts[0]
    retired = first.reconciliation is None and invocation_of(env, "attempt.1.1") is not None
    if retired:
        assert result_of(env, "attempt.1.1").error.kind == "NOT_STARTED"
    else:
        assert first.reconciliation is not None and first.reconciliation.actor_kind == "RUNNER"
    # the converged stores satisfy the product closure rules
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


@pytest.mark.parametrize("crash_after", range(1, FIRST_RUN_WRITES + 1))
async def test_a_crash_after_each_write_before_the_adapter_dies_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    factory = recording_factory(log, ("attempt.1.1",))
    await submit(env)
    counter = arm(monkeypatch, env, crash_after)
    with pytest.raises((Crash, ProcessDied)):
        await env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary()).run(
            env.key()
        )
    counter.crash_after = None
    runner = env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary())
    await finish_and_check(env, log, runner)


@pytest.mark.parametrize("crash_after", range(1, RECOVERY_WRITES + 1))
async def test_a_crash_after_each_write_of_the_recovery_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    factory = recording_factory(log, ("attempt.1.1",))
    await submit(env)
    counter = arm(monkeypatch, env, None)
    with pytest.raises(ProcessDied):
        await env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary()).run(
            env.key()
        )
    counter.count, counter.crash_after = 0, crash_after
    runner = env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary())
    with pytest.raises(Crash):
        await runner.run(env.key())
    counter.crash_after = None
    await finish_and_check(
        env,
        log,
        env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary()),
        interrupted_twice=crash_after in TWICE_INTERRUPTED,
    )


async def test_the_crash_matrix_covers_every_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    factory = recording_factory(log, ("attempt.1.1",))
    await submit(env)
    counter = arm(monkeypatch, env, None)
    with pytest.raises(ProcessDied):
        await env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary()).run(
            env.key()
        )
    assert counter.count == FIRST_RUN_WRITES
    counter.count = 0
    await env.new_runner(adapter_factory=factory, process_boundary=ScriptedBoundary()).run(
        env.key()
    )
    assert counter.count == RECOVERY_WRITES
    # the window named in TWICE_INTERRUPTED is the dispatch marker of the recovery's Attempt
    assert [counter.names[FIRST_RUN_WRITES + n - 1] for n in TWICE_INTERRUPTED] == [
        "mark_dispatched"
    ]


# Writes of a plain successful flow: submit, run to the review, record the review.
SUBMIT_WRITES = 3
PLAIN_RUN_WRITES = 10
REVIEW_WRITES = 6


def restarted(env: Any, log: list[str]) -> Any:
    """A fresh runner over the same stores, with a boundary that proves every profile empty."""
    return env.new_runner(
        adapter_factory=recording_factory(log), process_boundary=ScriptedBoundary()
    )


async def converge_plain(env: Any, log: list[str]) -> None:
    """Repeat the calls after a crash until the Task is COMPLETED (approved)."""
    outcome = await restarted(env, log).run(env.key())
    assert outcome.status in {"WAITING_FOR_APPROVAL", "CLOSED"}
    closed = await restarted(env, log).record_review(
        env.key(), decision="APPROVED", actor_id="user.owner"
    )
    assert closed.task_state == "COMPLETED"
    assert env.head().task.state == "COMPLETED"


@pytest.mark.parametrize("crash_after", range(1, SUBMIT_WRITES + 1))
async def test_a_crash_after_each_write_of_submit_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    counter = arm(monkeypatch, env, crash_after)
    with pytest.raises(Crash):
        await submit(env)
    counter.crash_after = None
    await submit(env)  # the repeat finishes whatever is missing
    await converge_plain(env, log)
    assert log == ["attempt.1.1"]


@pytest.mark.parametrize("crash_after", range(1, PLAIN_RUN_WRITES + 1))
async def test_a_crash_after_each_write_of_a_plain_run_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    await submit(env)
    counter = arm(monkeypatch, env, crash_after)
    with pytest.raises(Crash):
        await restarted(env, log).run(env.key())
    counter.crash_after = None
    await converge_plain(env, log)
    # the crash may have hit before or after the dispatch marker: never two executions
    assert len(log) == len(set(log)) and log[-1] in {"attempt.1.1", "attempt.1.2"}


@pytest.mark.parametrize("crash_after", range(1, REVIEW_WRITES + 1))
async def test_a_crash_after_each_write_of_the_review_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_after: int
) -> None:
    env = make_env(tmp_path)
    log: list[str] = []
    await submit(env)
    await restarted(env, log).run(env.key())
    counter = arm(monkeypatch, env, crash_after)
    with pytest.raises(Crash):
        await restarted(env, log).record_review(
            env.key(), decision="APPROVED", actor_id="user.owner"
        )
    counter.crash_after = None
    await converge_plain(env, log)
    assert log == ["attempt.1.1"]  # a stored review never dispatches again


async def test_the_plain_crash_matrices_cover_every_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    counter = arm(monkeypatch, env, None)
    await submit(env)
    assert counter.count == SUBMIT_WRITES
    counter.count = 0
    runner = env.new_runner(adapter_factory=recording_factory([]))
    await runner.run(env.key())
    assert counter.count == PLAIN_RUN_WRITES
    counter.count = 0
    await runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert counter.count == REVIEW_WRITES


# ---- 4. quota wait ------------------------------------------------------------------------


async def test_the_earliest_reset_hint_is_queryable_and_listed_when_due(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    early = datetime.now(UTC) + timedelta(hours=1)
    env.observer.answers = {
        "profile.alpha": reading("EXHAUSTED", reset_at=early + timedelta(hours=1)),
        "profile.beta": reading("EXHAUSTED", reset_at=early),
    }
    await submit(env)
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA" and outcome.reset_hint == early
    wait = await env.runner.quota_wait(env.key())
    assert wait is not None and wait.reset_hint == early and wait.unknown_count == 0
    assert wait.next_check_at == early + timedelta(seconds=60) == outcome.next_check_at
    restarted = env.new_runner()  # the record survives a restart
    assert (await restarted.due_quota_waits(early)).task_keys == ()
    before_due = await restarted.due_quota_waits(wait.next_check_at - timedelta(seconds=1))
    assert before_due.task_keys == ()
    assert (await restarted.due_quota_waits(wait.next_check_at)).task_keys == (env.key(),)


async def test_run_takes_exactly_one_observation_per_profile_for_a_due_task(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    hint = datetime.now(UTC) + timedelta(minutes=5)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=hint)}
    await submit(env)
    await env.runner.run(env.key())
    assert env.observer.calls == ["profile.alpha"]
    due = await env.runner.due_quota_waits(hint + timedelta(minutes=2))
    assert due.task_keys == (env.key(),)
    env.observer.calls.clear()
    env.observer.answers = {"profile.alpha": reading("AVAILABLE")}
    env.factory_queue.append(env.fake("SUCCESS"))
    resumed = await env.runner.run(due.task_keys[0])
    assert resumed.status == "WAITING_FOR_APPROVAL"
    assert env.observer.calls == ["profile.alpha"]  # exactly one fresh observation
    # the Task no longer waits: no record, not listed
    assert await env.runner.quota_wait(env.key()) is None
    assert (await env.runner.due_quota_waits(hint + timedelta(days=1))).task_keys == ()


async def test_two_exhausted_profiles_are_observed_once_each_on_resume(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    hint = datetime.now(UTC) + timedelta(minutes=5)
    env.observer.default = reading("EXHAUSTED", reset_at=hint)
    await submit(env)
    await env.runner.run(env.key())
    env.observer.calls.clear()
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA"
    assert env.observer.calls == ["profile.alpha", "profile.beta"]


async def test_an_observation_failure_does_not_record_a_quota_wait(tmp_path: Path) -> None:
    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    env = make_env(tmp_path, profiles=("alpha",))
    env.observer.answers = {"profile.alpha": RuntimeError("observer down")}
    await submit(env)
    first = await env.runner.run(env.key())
    assert first.status == "OBSERVATION_FAILED"
    assert env.head().task.state == "RUNNING"
    assert env.bundle().steps == () and env.bundle().attempts == ()
    assert await env.runner.quota_wait(env.key()) is None
    retries = QuotaObservationRetryRegistry(env.state_root / "runner-quota-observation-retries")
    assert retries.get(env.key().project_id, env.key().task_id) is not None
    assert (await env.runner.due_quota_waits(datetime.now(UTC) + timedelta(days=1))).task_keys == ()
    again = await env.runner.run(env.key())
    assert again.status == "OBSERVATION_FAILED"
    assert env.head().task.state == "RUNNING"
    assert await env.runner.quota_wait(env.key()) is None


async def test_unresolved_observations_never_advance_an_attempt(tmp_path: Path) -> None:
    settings = ProductRunnerSettings(
        required_capability_ids=("execution.fake_fixture",),
        quota_backoff_seconds=300,
        quota_backoff_max_seconds=500,
    )
    env = make_env(tmp_path, profiles=("alpha",), settings=settings)
    env.observer.answers = {"profile.alpha": RuntimeError("observer down")}
    await submit(env)
    for _ in range(3):
        outcome = await env.runner.run(env.key())
        assert outcome.status == "OBSERVATION_FAILED"
    assert env.head().task.state == "RUNNING"
    assert env.bundle().steps == () and env.bundle().attempts == ()
    assert await env.runner.quota_wait(env.key()) is None


async def test_missing_and_unreadable_wait_records_are_due_and_recheck_quota(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    hint = datetime.now(UTC) + timedelta(hours=1)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=hint)}
    await submit(env)
    await env.runner.run(env.key())
    directory = env.state_root / "runner-quota-waits"
    record = directory / "projects" / env.key().project_id / "task.one.json"
    assert record.is_file() and (record.stat().st_mode & 0o077) == 0
    far = hint + timedelta(days=1)
    # unreadable record: due now (one extra observation is the safe direction)
    record.write_text("{not json")
    assert (await env.runner.due_quota_waits(datetime.now(UTC))).task_keys == (env.key(),)
    record.unlink()
    assert (await env.runner.due_quota_waits(datetime.now(UTC))).task_keys == (env.key(),)
    env.observer.calls.clear()
    outcome = await env.runner.visit_due_quota_wait(env.key())
    assert outcome is not None and outcome.status == "WAITING_FOR_QUOTA"
    assert env.observer.calls == ["profile.alpha"]
    assert attempts(env) == []
    assert await env.runner.quota_wait(env.key()) is not None
    assert (await env.runner.due_quota_waits(datetime.now(UTC))).task_keys == ()
    # a record of a Task that is not waiting is ignored
    stale = directory / "task.other.json"
    stale.write_text("{}")
    assert (await env.runner.due_quota_waits(far)).task_keys == (env.key(),)


@pytest.mark.parametrize("lost_index", ["missing", "expired"])
async def test_failed_observation_after_lost_wait_uses_durable_retry_schedule(
    tmp_path: Path, lost_index: str
) -> None:
    import json

    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    now = datetime.now(UTC)
    settings = ProductRunnerSettings(
        required_capability_ids=("execution.fake_fixture",),
        quota_backoff_seconds=30,
        quota_backoff_max_seconds=60,
    )
    env = make_env(tmp_path, profiles=("alpha",), settings=settings)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=now - timedelta(1))}
    await submit(env)
    await env.runner.run(env.key())
    wait_path = (
        env.state_root / "runner-quota-waits" / "projects" / env.key().project_id / "task.one.json"
    )
    if lost_index == "missing":
        wait_path.unlink()
    else:
        data = json.loads(wait_path.read_text())
        data["next_check_at"] = (now - timedelta(seconds=1)).isoformat()
        wait_path.write_text(json.dumps(data))

    env.observer.answers = {"profile.alpha": RuntimeError("observer unavailable")}
    first = await env.runner.visit_due_quota_wait(env.key())
    assert first is not None and first.status == "OBSERVATION_FAILED"
    retries = QuotaObservationRetryRegistry(env.state_root / "runner-quota-observation-retries")
    scheduled = retries.get(env.key().project_id, env.key().task_id)
    assert scheduled is not None
    assert scheduled.failure_count == 1 and scheduled.failed_at >= now
    assert scheduled.next_retry_at == scheduled.failed_at + timedelta(seconds=30)
    wait_after_failure = await env.runner.quota_wait(env.key())
    if lost_index == "missing":
        assert wait_after_failure is None
    else:
        assert wait_after_failure is not None
        assert wait_after_failure.next_check_at < scheduled.failed_at
    assert attempts(env) == []

    env.observer.calls.clear()
    restarted = env.new_runner()
    for _ in range(3):
        before_retry = await restarted.due_quota_waits(
            scheduled.next_retry_at - timedelta(microseconds=1)
        )
        assert before_retry.task_keys == ()
    assert await restarted.visit_due_quota_wait(env.key()) is None
    assert env.observer.calls == []
    assert attempts(env) == []

    env.observer.answers = {
        "profile.alpha": reading(
            "EXHAUSTED", reset_at=scheduled.next_retry_at - timedelta(seconds=1)
        )
    }
    outcome = await env.new_runner(
        clock=lambda: max(scheduled.next_retry_at, datetime.now(UTC))
    ).visit_due_quota_wait(env.key())
    assert outcome is not None and outcome.status == "WAITING_FOR_QUOTA"
    assert env.observer.calls == ["profile.alpha"]
    assert attempts(env) == []
    assert retries.get(env.key().project_id, env.key().task_id) is None
    restored = await env.new_runner().quota_wait(env.key())
    assert restored is not None and restored.next_check_at > scheduled.next_retry_at


async def test_observation_retry_backoff_is_monotonic_and_project_task_scoped(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    settings = ProductRunnerSettings(
        required_capability_ids=("execution.fake_fixture",),
        quota_backoff_seconds=10,
        quota_backoff_max_seconds=15,
    )
    registry = QuotaObservationRetryRegistry(tmp_path / "retry-index")
    first_at = datetime.now(UTC)
    first = registry.record_failure("project.alpha", "task.same", first_at, settings)
    second_at = first.next_retry_at
    second = QuotaObservationRetryRegistry(tmp_path / "retry-index").record_failure(
        "project.alpha", "task.same", second_at, settings
    )
    assert first.failure_count == 1
    assert second.failure_count == 2
    assert second.next_retry_at == second.failed_at + timedelta(seconds=15)
    assert registry.get("project.beta", "task.same") is None
    assert registry.get("project.alpha", "task.other") is None
    assert registry.get("project.alpha", "task.same") == second
    backward = registry.record_failure(
        "project.alpha", "task.same", first_at - timedelta(seconds=1), settings
    )
    assert backward.failure_count == 3
    assert backward.failed_at < second.failed_at
    assert backward.next_retry_at > second.next_retry_at


async def test_malformed_observation_retry_fails_closed_during_discovery(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    env = make_env(tmp_path, profiles=("alpha",))
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=later(-1))}
    await submit(env)
    await env.runner.run(env.key())
    (env.state_root / "runner-quota-waits" / "projects" / PROJECT / "task.one.json").unlink()
    env.observer.answers = {"profile.alpha": RuntimeError("observer unavailable")}
    await env.runner.visit_due_quota_wait(env.key())
    retries = QuotaObservationRetryRegistry(env.state_root / "runner-quota-observation-retries")
    path = (
        env.state_root / "runner-quota-observation-retries" / "projects" / PROJECT / "task.one.json"
    )
    assert retries.get(PROJECT, "task.one") is not None
    path.write_text("{not json")
    with pytest.raises(RunnerBlocked, match="retry schedule is unreadable"):
        await env.runner.due_quota_waits(datetime.now(UTC) + timedelta(days=1))
    with pytest.raises(RunnerBlocked, match="retry schedule is unreadable"):
        await env.runner.visit_due_quota_wait(env.key())


async def test_retry_record_is_cleared_when_waiting_task_leaves_quota_wait(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_runner_waits import QuotaObservationRetryRegistry

    now = datetime.now(UTC)
    settings = ProductRunnerSettings(
        required_capability_ids=("execution.fake_fixture",),
        quota_backoff_seconds=1,
        quota_backoff_max_seconds=1,
    )
    env = make_env(tmp_path, profiles=("alpha",), settings=settings)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=now - timedelta(1))}
    await submit(env)
    await env.runner.run(env.key())
    wait_path = (
        env.state_root / "runner-quota-waits" / "projects" / env.key().project_id / "task.one.json"
    )
    wait_path.unlink()
    env.observer.answers = {"profile.alpha": RuntimeError("observer unavailable")}
    await env.new_runner(
        clock=lambda: datetime.now(UTC) - timedelta(seconds=2)
    ).visit_due_quota_wait(env.key())
    retries = QuotaObservationRetryRegistry(env.state_root / "runner-quota-observation-retries")
    scheduled = retries.get(env.key().project_id, env.key().task_id)
    assert scheduled is not None
    env.observer.answers = {"profile.alpha": reading("AVAILABLE")}
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.new_runner().visit_due_quota_wait(env.key())
    assert outcome is not None and outcome.status == "WAITING_FOR_APPROVAL"
    assert retries.get(env.key().project_id, env.key().task_id) is None
    assert attempts(env) == [("attempt.1.1", "SUCCEEDED")]


async def test_out_of_range_utc_wait_timestamp_is_due_during_scan_and_locked_visit(
    tmp_path: Path,
) -> None:
    import json

    env = make_env(tmp_path, profiles=("alpha",))
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=later(3600))}
    await submit(env)
    await env.runner.run(env.key())
    record = (
        env.state_root / "runner-quota-waits" / "projects" / env.key().project_id / "task.one.json"
    )
    data = json.loads(record.read_text())
    data["next_check_at"] = "0001-01-01T00:00:00+01:00"
    record.write_text(json.dumps(data))
    assert await env.runner.quota_wait(env.key()) is None
    page = await env.runner.due_quota_waits(later(0))
    assert page.task_keys == (env.key(),)
    env.observer.answers = {"profile.alpha": reading("AVAILABLE")}
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.runner.visit_due_quota_wait(env.key())
    assert outcome is not None and outcome.status == "WAITING_FOR_APPROVAL"


async def test_page_reconciliation_returns_continuation_for_page_without_due_waits(
    tmp_path: Path,
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    await submit(env, "task.one")
    await submit(env, "task.two")
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=later(3600))}
    await env.runner.run(env.key("task.two"))
    first = await env.runner.due_quota_waits(later(7200), page_size=1)
    assert first.task_keys == ()
    assert first.next_cursor is not None
    second = await env.runner.due_quota_waits(later(7200), after=first.next_cursor, page_size=1)
    assert second.task_keys == (env.key("task.two"),)
    assert second.next_cursor is None
    assert env.observer.calls == ["profile.alpha"]
    assert env.contexts == []


async def test_page_arguments_are_rejected_before_task_store_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    calls = 0
    original = env.task_store.list_project_tasks

    def counted(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(env.task_store, "list_project_tasks", counted)
    with pytest.raises(RunnerRefused, match="aware datetime"):
        await env.runner.due_quota_waits(datetime(2026, 11, 4))
    with pytest.raises(RunnerRefused, match="page_size"):
        await env.runner.due_quota_waits(later(0), page_size=0)
    assert calls == 0


async def test_task_store_page_failure_returns_no_reconciliation_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)

    def failed(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("TaskStore unavailable")

    monkeypatch.setattr(env.task_store, "list_project_task_heads", failed)
    with pytest.raises(RuntimeError, match="TaskStore unavailable"):
        await env.runner.due_quota_waits(later(0))
    assert env.observer.calls == []
    assert env.contexts == []


async def test_due_visit_rechecks_matching_legacy_hint_and_explicit_run_stays_explicit(
    tmp_path: Path,
) -> None:
    import os

    env = make_env(tmp_path, profiles=("alpha",))
    hint = later(3600)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=hint)}
    await submit(env)
    await env.runner.run(env.key())
    qualified = (
        env.state_root / "runner-quota-waits" / "projects" / env.key().project_id / "task.one.json"
    )
    legacy = env.state_root / "runner-quota-waits" / "task.one.json"
    os.replace(qualified, legacy)
    candidate_page = await env.runner.due_quota_waits(hint + timedelta(hours=1))
    assert candidate_page.task_keys == (env.key(),)
    env.observer.calls.clear()
    assert await env.runner.visit_due_quota_wait(env.key()) is None
    assert env.observer.calls == []
    env.observer.answers = {"profile.alpha": reading("AVAILABLE")}
    env.factory_queue.append(env.fake("SUCCESS"))
    outcome = await env.runner.run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    env.observer.calls.clear()
    assert await env.runner.visit_due_quota_wait(env.key()) is None
    assert env.observer.calls == []


async def test_wait_files_and_runner_locks_are_project_qualified(tmp_path: Path) -> None:
    from agent_harness.core.product_runner_waits import QuotaWait, QuotaWaitRegistry
    from agent_harness.state import TaskKey

    env = make_env(tmp_path)
    registry = QuotaWaitRegistry(env.state_root / "runner-quota-waits")
    first = QuotaWait(
        project_id="project.one",
        task_id="task.same",
        reset_hint=None,
        next_check_at=later(600),
        observed_at=later(0),
    )
    second = first.__class__(
        project_id="project.two",
        task_id=first.task_id,
        reset_hint=None,
        next_check_at=later(1200),
        observed_at=first.observed_at,
    )
    registry.record(first)
    registry.record(second)
    assert registry.get("project.one", "task.same") == first
    assert registry.get("project.two", "task.same") == second
    with env.runner._lock(TaskKey(project_id="project.one", task_id="task.same")):
        with env.runner._lock(TaskKey(project_id="project.two", task_id="task.same")):
            pass


def test_quota_wait_registry_existing_only_does_not_create_or_repair_directory(
    tmp_path: Path,
) -> None:
    from agent_harness.core.product_runner_waits import QuotaWaitRegistry

    directory = tmp_path / "runner-quota-waits"
    with pytest.raises(ValueError, match="required Product Runtime directory"):
        QuotaWaitRegistry(directory, existing_only=True)
    assert not directory.exists()

    directory.mkdir(mode=0o700)
    directory.chmod(0o700)
    QuotaWaitRegistry(directory, existing_only=True)
    directory.rmdir()
    with pytest.raises(ValueError, match="required Product Runtime directory"):
        QuotaWaitRegistry(directory, existing_only=True)
    assert not directory.exists()


def test_wrong_project_legacy_wait_is_a_miss_and_is_never_cleaned(tmp_path: Path) -> None:
    import os

    from agent_harness.core.product_runner_waits import QuotaWait, QuotaWaitRegistry

    directory = tmp_path / "runner-quota-waits"
    registry = QuotaWaitRegistry(directory)
    foreign = QuotaWait(
        project_id="project.two",
        task_id="task.same",
        reset_hint=None,
        next_check_at=later(600),
        observed_at=later(0),
    )
    registry.record(foreign)
    qualified = directory / "projects" / "project.two" / "task.same.json"
    legacy = directory / "task.same.json"
    os.replace(qualified, legacy)
    assert registry.get("project.one", "task.same") is None
    local = QuotaWait(
        project_id="project.one",
        task_id="task.same",
        reset_hint=None,
        next_check_at=later(1200),
        observed_at=foreign.observed_at,
    )
    registry.record(local)
    assert legacy.is_file()
    assert registry.get("project.two", "task.same") == foreign
    registry.remove("project.one", "task.same")
    assert legacy.is_file()
    assert registry.get("project.two", "task.same") == foreign


def test_project_id_matching_legacy_filename_does_not_block_qualified_record(
    tmp_path: Path,
) -> None:
    import os

    from agent_harness.core.product_runner_waits import QuotaWait, QuotaWaitRegistry

    directory = tmp_path / "runner-quota-waits"
    registry = QuotaWaitRegistry(directory)
    foreign = QuotaWait(
        project_id="other.project",
        task_id="task.same",
        reset_hint=None,
        next_check_at=later(600),
        observed_at=later(0),
    )
    registry.record(foreign)
    foreign_path = directory / "projects" / "other.project" / "task.same.json"
    legacy = directory / "task.same.json"
    os.replace(foreign_path, legacy)
    local = QuotaWait(
        project_id="task.same.json",
        task_id="task.same",
        reset_hint=None,
        next_check_at=later(1200),
        observed_at=foreign.observed_at,
    )
    registry.record(local)
    qualified = directory / "projects" / "task.same.json" / "task.same.json"
    assert registry.get("task.same.json", "task.same") == local
    assert qualified.is_file()
    assert legacy.is_file()
    assert registry.get("other.project", "task.same") == foreign


async def test_a_crash_between_the_wait_record_and_the_task_write_converges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, profiles=("alpha",))
    hint = datetime.now(UTC) + timedelta(hours=1)
    env.observer.answers = {"profile.alpha": reading("EXHAUSTED", reset_at=hint)}
    await submit(env)
    crash_on(
        monkeypatch,
        env.task_store,
        "write_task",
        when=lambda request: request.task.state == "WAITING_FOR_QUOTA",
    )
    with pytest.raises(Crash):
        await env.runner.run(env.key())
    # the record exists but the Task still runs: it is not listed as waiting
    assert await env.runner.quota_wait(env.key()) is not None
    assert env.head().task.state == "RUNNING"
    assert (await env.runner.due_quota_waits(hint + timedelta(days=1))).task_keys == ()
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA" and env.head().task.state == "WAITING_FOR_QUOTA"
    assert (await env.runner.due_quota_waits(hint + timedelta(days=1))).task_keys == (env.key(),)


# ---- 5. a SWITCH target that became ineligible ---------------------------------------------


async def interrupted_switch(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """alpha hits its quota, the SWITCH opens step.2 for beta, then the process dies."""
    await submit(env)
    env.factory_queue.extend([env.fake("VERIFIED_QUOTA"), env.fake("SUCCESS")])
    crash_on(
        monkeypatch,
        env.execution_store,
        "write_run_bundle",
        when=lambda request: any(a.attempt_id == "attempt.2.1" for a in request.bundle.attempts),
    )
    with pytest.raises(Crash):
        await env.runner.run(env.key())
    bundle = env.bundle()
    assert [(s.step_id, s.agent_id, s.state) for s in bundle.steps] == [
        ("step.1", "agent.alpha", "FAILED"),
        ("step.2", "agent.beta", "PENDING"),
    ]
    assert [a.attempt_id for a in bundle.attempts] == ["attempt.1.1"]


async def test_a_switch_target_that_became_ineligible_is_replaced_by_an_eligible_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, settings=fast_quota_settings())
    await interrupted_switch(env, monkeypatch)
    env.observer.answers = {
        "profile.alpha": reading("AVAILABLE"),
        "profile.beta": reading("EXHAUSTED", reset_at=datetime.now(UTC) + timedelta(hours=1)),
    }
    env.factory_queue.clear()
    env.factory_queue.append(env.fake("SUCCESS"))
    await after_quota_backoff()
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert [(s.step_id, s.agent_id, s.state, s.end_reason) for s in bundle.steps] == [
        ("step.1", "agent.alpha", "FAILED", "QUOTA"),
        ("step.2", "agent.beta", "FAILED", "QUOTA"),
        ("step.3", "agent.alpha", "COMPLETED", None),
    ]
    assert [(a.attempt_id, a.agent_id) for a in bundle.attempts] == [
        ("attempt.1.1", "agent.alpha"),
        ("attempt.3.1", "agent.alpha"),
    ]
    closed = await env.runner.record_review(env.key(), decision="APPROVED", actor_id="user.owner")
    assert closed.task_state == "COMPLETED"


async def test_a_switch_target_that_became_ineligible_waits_when_nobody_is_eligible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, settings=fast_quota_settings())
    await interrupted_switch(env, monkeypatch)
    soon = datetime.now(UTC) + timedelta(hours=1)
    env.observer.answers = {
        "profile.alpha": reading("EXHAUSTED", reset_at=soon + timedelta(hours=1)),
        "profile.beta": reading("EXHAUSTED", reset_at=soon),
    }
    await after_quota_backoff()
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA" and outcome.reset_hint == soon
    assert [(s.step_id, s.state) for s in env.bundle().steps] == [
        ("step.1", "FAILED"),
        ("step.2", "PENDING"),
    ]
    # the target is eligible again: it keeps its Step and runs there
    env.observer.answers = {"profile.beta": reading("AVAILABLE")}
    env.factory_queue.append(env.fake("SUCCESS"))
    await after_quota_backoff()
    resumed = await env.new_runner().run(env.key())
    assert resumed.status == "WAITING_FOR_APPROVAL"
    assert [a.attempt_id for a in env.bundle().attempts] == ["attempt.1.1", "attempt.2.1"]


async def test_unresolved_switch_target_observation_does_not_replace_or_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path)
    await interrupted_switch(env, monkeypatch)
    env.observer.answers = {
        "profile.alpha": reading("EXHAUSTED"),
        "profile.beta": reading("AVAILABLE", billing="UNKNOWN"),
    }
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "OBSERVATION_FAILED"
    assert env.head().task.state == "RUNNING"
    assert [(step.step_id, step.state) for step in env.bundle().steps] == [
        ("step.1", "FAILED"),
        ("step.2", "PENDING"),
    ]
    assert [attempt.attempt_id for attempt in env.bundle().attempts] == ["attempt.1.1"]
    assert await env.runner.quota_wait(env.key()) is None


async def test_empty_switch_selection_reuses_observed_account_exclusions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = "b" * 64
    env = make_env(tmp_path, shared_account={"alpha": shared})
    await interrupted_switch(env, monkeypatch)
    env.observer.calls.clear()
    env.observer.answers = {
        "profile.beta": reading(
            "EXHAUSTED", reset_at=datetime.now(UTC) + timedelta(hours=1), account=shared
        ),
        "profile.alpha": reading("AVAILABLE", account=shared),
    }
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "WAITING_FOR_QUOTA"
    assert env.observer.calls == ["profile.beta"]
    assert [(step.step_id, step.state) for step in env.bundle().steps] == [
        ("step.1", "FAILED"),
        ("step.2", "PENDING"),
    ]


async def test_a_replaced_switch_target_respects_the_step_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = make_env(tmp_path, limits=(3, 2, 8), settings=fast_quota_settings())
    await interrupted_switch(env, monkeypatch)
    env.observer.answers = {
        "profile.alpha": reading("AVAILABLE"),
        "profile.beta": reading("EXHAUSTED"),
    }
    await after_quota_backoff()
    outcome = await env.new_runner().run(env.key())
    assert outcome.status == "CLOSED" and outcome.task_state == "FAILED"
    bundle = env.bundle()
    assert [(s.state, s.end_reason) for s in bundle.steps] == [
        ("FAILED", "QUOTA"),
        ("FAILED", "LIMIT_REACHED"),
    ]
    assert bundle.run.state == "FAILED" and bundle.run.end_reason == "LIMIT_REACHED"


# ---- misc ---------------------------------------------------------------------------------


def test_the_new_sources_stay_ascii() -> None:
    root = Path(__file__).resolve().parents[2]
    for name in (
        "src/agent_harness/core/product_runner.py",
        "src/agent_harness/core/product_runner_waits.py",
        "docs/PRODUCT_RUNNER.md",
    ):
        (root / name).read_bytes().decode("ascii")
