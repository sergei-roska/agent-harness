"""Whole ProductRunner path with a real Codex adapter and the offline fake app-server."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from codex_runner_support import (
    PROJECT,
    build_codex_env,
    successful_approval_scenario,
)
from scope_support import USER_MANAGER_AVAILABLE, stop_units

from agent_harness.contracts import RunScope
from agent_harness.core.product_snapshot import SnapshotTestOnlyRefused
from agent_harness.core.workspaces import workspace_ref
from agent_harness.providers.codex.launch import ScopeSettings, list_profile_units, try_lock_profile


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
