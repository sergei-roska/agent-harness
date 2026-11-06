"""Whole ProductRunner path with a real Codex adapter and the offline fake app-server."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from codex_runner_support import (
    PROJECT,
    build_codex_env,
    successful_approval_scenario,
)
from product_runner_support import reading
from scope_support import USER_MANAGER_AVAILABLE, stop_units

from agent_harness.contracts import (
    ProviderError,
    ProviderEventBatch,
    ProviderExecutionResult,
    RunScope,
)
from agent_harness.core import product_runner as product_runner_module
from agent_harness.core import product_runner_select
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.core.product_snapshot import SnapshotTestOnlyRefused
from agent_harness.core.workspaces import workspace_ref
from agent_harness.providers import ProviderAdapterResult
from agent_harness.providers.codex.adapter import CodexRoleEnforcementUnavailableError
from agent_harness.providers.codex.launch import ScopeSettings, list_profile_units, try_lock_profile
from agent_harness.roles import developer_role


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_product_runner_accepts_real_adapter_path_with_fake_server(tmp_path: Path) -> None:
    env = build_codex_env(tmp_path)
    try:
        env.scenario_path.write_text(json.dumps(successful_approval_scenario()), encoding="utf-8")
        key = await env.runner.submit(
            task_id="task.codex-runner",
            goal="Create proof.txt.",
            acceptance_criteria=("proof.txt contains accepted.",),
            snapshot_id="snapshot.codex-runner",
        )

        outcome = await env.runner.run(key)

        assert outcome.status == "WAITING_FOR_APPROVAL"
        result_file = env.workspaces.resolve(workspace_ref(key.task_id)) / "proof.txt"
        assert result_file.read_text() == "accepted\n"
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        stored = env.execution_store.get_run_bundle(scope)
        assert stored is not None
        run_bundle = stored.bundle
        assert run_bundle.attempts[0].outcome == "SUCCEEDED"
        assert run_bundle.actions[0].outcome == "SUCCEEDED"
        assert run_bundle.artifacts
        invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result is not None and result.outcome == "SUCCEEDED"
        journal = env.invocation_store.get_live_actions_for_attempt(scope, "attempt.1.1")
        assert [entry.kind for entry in journal] == ["INTENT", "DECISION"]
        assert journal[1].decision is not None and journal[1].decision.allowed is True

        receipt = await env.runner.record_review(key, decision="APPROVED", actor_id="user.owner")
        assert receipt.task_state == "COMPLETED"
        task_head = env.task_store.get_task(key)
        assert task_head is not None and task_head.task.state == "COMPLETED"
        received = env.received_log.read_text().splitlines()
        assert any("account/rateLimits/read" in line for line in received)
        assert any("thread/start" in line for line in received)
        assert await list_profile_units(ScopeSettings(), env.profile_id) == ()
        lock = try_lock_profile(env.profiles_root, env.profile_id)
        assert lock is not None
        lock.release()
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
async def test_product_runner_gates_retained_codex_thread_before_process_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_codex_env(tmp_path)
    original_factory = env.runner._adapter_factory
    observed_resumes: list[tuple[Any, str | None]] = []
    factory_calls = 0

    async def available(_profile_id: str) -> QuotaReading:
        return reading()

    class RetainedFailureAdapter:
        def __init__(self, capabilities: Any) -> None:
            self.capabilities = capabilities

        async def execute(
            self, request: Any, _snapshot: Any, _attempt: Any, **_kwargs: Any
        ) -> ProviderAdapterResult:
            assert "session.resume" not in request.required_capability_ids
            observed_at = datetime.now(UTC)
            result = ProviderExecutionResult(
                request_id=request.request_id,
                scope=request.scope,
                attempt_id=request.attempt_id,
                outcome="FAILED",
                started_at=observed_at,
                finished_at=observed_at,
                observed_at=observed_at,
                process_terminated=True,
                effects="NONE",
                error=ProviderError(
                    kind="TRANSIENT_FAILURE",
                    message="Seed a retained session for the retry.",
                    observed_at=observed_at,
                ),
                provider_session_ref="thread.retained",
            )
            return ProviderAdapterResult(
                exchange=ProviderEventBatch(request=request, result=result)
            )

    class CapturingAdapter:
        def __init__(self, adapter: Any) -> None:
            self._adapter = adapter
            self.capabilities = adapter.capabilities

        async def execute(
            self,
            request: Any,
            snapshot: Any,
            attempt: Any,
            *,
            resume_session_ref: str | None = None,
            **kwargs: Any,
        ) -> ProviderAdapterResult:
            observed_resumes.append((request, resume_session_ref))
            result: ProviderAdapterResult = await self._adapter.execute(
                request,
                snapshot,
                attempt,
                resume_session_ref=resume_session_ref,
                **kwargs,
            )
            return result

    def adapter_factory(context: Any) -> Any:
        nonlocal factory_calls
        adapter = original_factory(context)
        factory_calls += 1
        if factory_calls == 1:
            return RetainedFailureAdapter(adapter.capabilities)
        return CapturingAdapter(adapter)

    monkeypatch.setattr(env.runner, "_adapter_factory", adapter_factory)
    monkeypatch.setattr(env.runner, "_observer", available)

    async def direct_call(function: Any, /, *args: Any, **kwargs: Any) -> Any:
        return function(*args, **kwargs)

    async def permits_attempt(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(env.runner, "_call", direct_call)
    monkeypatch.setattr(product_runner_select, "agent_permits", permits_attempt)
    monkeypatch.setattr(product_runner_module, "agent_permits", permits_attempt)
    key = await env.runner.submit(
        task_id="task.resume-gate",
        goal="Refuse a resume whose capability is unknown.",
        acceptance_criteria=("No Codex process starts for the retained thread.",),
        snapshot_id="snapshot.codex-runner",
    )
    await env.runner.run(key)

    assert observed_resumes
    assert all(
        "session.resume" in request.required_capability_ids for request, _ in observed_resumes
    )
    assert all(ref == "thread.retained" for _, ref in observed_resumes)
    scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
    second = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.2")
    assert second is not None and second.receipt is not None
    result = second.receipt.response.exchange.result
    assert result is not None and result.error is not None
    assert result.error.kind == "UNSUPPORTED_CAPABILITY"
    assert "session.resume" in result.error.message
    assert not env.received_log.exists()


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_test_only_provenance_refuses_real_adapter_before_thread_start(
    tmp_path: Path,
) -> None:
    env = build_codex_env(tmp_path, status="TEST_ONLY")
    try:
        key = await env.runner.submit(
            task_id="task.test-only",
            goal="Must not dispatch.",
            acceptance_criteria=("The adapter is refused.",),
            snapshot_id="snapshot.codex-runner",
        )
        with pytest.raises(SnapshotTestOnlyRefused):
            await env.runner.run(key)
        if env.received_log.exists():
            methods = [
                json.loads(line).get("method") for line in env.received_log.read_text().splitlines()
            ]
            assert "thread/start" not in methods
            assert "turn/start" not in methods
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mutated", [False, True])
async def test_approved_developer_role_refuses_before_step_attempt_invocation_or_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutated: bool
) -> None:
    role = developer_role()
    if mutated:
        role = role.model_copy(
            update={
                "name": "Renamed definition",
                "base_instructions": "Mutated instructions cannot enable execution.",
            }
        )
    env = build_codex_env(
        tmp_path,
        role_definition=role,
    )

    async def available(profile_id: str) -> QuotaReading:
        return reading()

    monkeypatch.setattr(env.runner, "_observer", available)
    key = await env.runner.submit(
        task_id="task.developer-refusal",
        goal="Must not dispatch.",
        acceptance_criteria=("Execution is refused before an Attempt exists.",),
        snapshot_id="snapshot.codex-runner",
    )

    with pytest.raises(CodexRoleEnforcementUnavailableError) as refused:
        await env.runner.run(key)

    assert refused.value.code == "ROLE_ENFORCEMENT_UNAVAILABLE"
    assert refused.value.role_id == "role.developer"
    assert refused.value.role_revision == role.revision
    assert refused.value.profile_id == env.profile_id
    scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
    stored = env.execution_store.get_run_bundle(scope)
    assert stored is not None
    assert stored.bundle.steps == ()
    assert stored.bundle.attempts == ()
    assert env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1") is None
    assert not env.received_log.exists()
