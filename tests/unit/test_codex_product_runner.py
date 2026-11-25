"""Whole ProductRunner path with a real Codex adapter and the offline fake app-server."""

from __future__ import annotations

import asyncio
import dataclasses
import json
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

from agent_harness.contracts import RunScope
from agent_harness.core.product_dispatch import GenerationDispatchHandoff
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.core.product_snapshot import SnapshotTestOnlyRefused
from agent_harness.core.workspaces import workspace_ref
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
        assert env.invocation_store.get_provider_session_ref(scope, "attempt.1.1") == "thr-1"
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
async def test_same_profile_continuation_starts_fresh_codex_thread_with_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_codex_env(tmp_path)
    first = successful_approval_scenario()
    first["turn"] = [
        *first["turn"][:-1],
        {
            "op": "complete",
            "status": "failed",
            "error": {"message": "usage limit", "codexErrorInfo": "usageLimitExceeded"},
        },
    ]
    env.scenario_path.write_text(json.dumps(first), encoding="utf-8")
    build_adapter = env.runner._build_adapter
    builds = 0

    def switch_second_attempt(key: Any, bundle: Any, agent: Any) -> Any:
        nonlocal builds
        builds += 1
        if builds == 2:
            second = successful_approval_scenario()
            second["thread_id"] = "thr-2"
            env.scenario_path.write_text(json.dumps(second), encoding="utf-8")
        return build_adapter(key, bundle, agent)

    monkeypatch.setattr(env.runner, "_build_adapter", switch_second_attempt)
    try:
        key = await env.runner.submit(
            task_id="task.codex-continuation",
            goal="Create continuation proof.",
            acceptance_criteria=("The fake continuation completes.",),
            snapshot_id="snapshot.codex-runner",
        )
        assert (await env.runner.run(key)).status == "WAITING_FOR_QUOTA"
        monkeypatch.setattr(
            env.runner,
            "_settings",
            dataclasses.replace(
                env.runner._settings,
                quota_check_delay_seconds=0,
                quota_backoff_seconds=1,
                quota_backoff_max_seconds=1,
            ),
        )
        await asyncio.sleep(1.2)
        outcome = await env.runner.run(key)
        assert outcome.status == "WAITING_FOR_APPROVAL"
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        bundle = env.execution_store.get_run_bundle(scope)
        assert bundle is not None
        assert [item.attempt_id for item in bundle.bundle.attempts] == [
            "attempt.1.1",
            "attempt.1.2",
        ]
        first_invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        second_invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.2")
        assert first_invocation is not None and second_invocation is not None
        assert env.invocation_store.get_provider_session_ref(scope, "attempt.1.1") == "thr-1"
        assert env.invocation_store.get_provider_session_ref(scope, "attempt.1.2") == "thr-2"
        instructions = second_invocation.plan.request.instructions
        assert "Create continuation proof." in instructions
        assert "Diff against the base:" in instructions and "+accepted" in instructions
        assert "Created proof.txt." in instructions
        methods = [
            json.loads(line).get("method") for line in env.received_log.read_text().splitlines()
        ]
        assert methods.count("thread/start") == 2
        assert methods.count("turn/start") == 2
        assert "thread/resume" not in methods
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_generation_handoff_binds_codex_thread_before_fenced_turn_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handoff = GenerationDispatchHandoff("generation.codex", handoff_timeout_seconds=5)
    env = build_codex_env(
        tmp_path,
        dispatch_handoff=handoff,
        dispatch_generation="generation.codex",
    )
    env.scenario_path.write_text(
        json.dumps(
            {
                "effective": {
                    "sandbox": {
                        "type": "workspaceWrite",
                        "networkAccess": False,
                        "excludeSlashTmp": True,
                        "excludeTmpdirEnvVar": True,
                    }
                },
                "turn": [{"op": "complete", "status": "completed"}],
            }
        ),
        encoding="utf-8",
    )
    observations: list[str] = []
    bind = env.invocation_store.bind_provider_session

    def observe_binding(key: Any, provider_session_ref: str) -> str:
        methods = [
            json.loads(line).get("method") for line in env.received_log.read_text().splitlines()
        ]
        assert "thread/start" in methods
        assert "turn/start" not in methods
        invocation = env.invocation_store.get_invocation(key)
        assert invocation is not None and invocation.phase == "PLANNED"
        value = bind(key, provider_session_ref)
        assert (
            env.invocation_store.get_provider_session_ref(key.scope, key.attempt_id)
            == provider_session_ref
        )
        observations.append(provider_session_ref)
        return value

    monkeypatch.setattr(env.invocation_store, "bind_provider_session", observe_binding)
    try:
        key = await env.runner.submit(
            task_id="task.codex-handoff",
            goal="Complete one offline provider Attempt.",
            acceptance_criteria=("The fake turn completes.",),
            snapshot_id="snapshot.codex-runner",
        )
        await env.runner.run(key)
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        stored = env.execution_store.get_run_bundle(scope)
        assert stored is not None
        assert len(stored.bundle.attempts) == 1
        assert stored.bundle.attempts[0].outcome == "SUCCEEDED"
        assert env.invocation_store.get_provider_session_ref(scope, "attempt.1.1") == "thr-1"
        methods = [
            json.loads(line).get("method") for line in env.received_log.read_text().splitlines()
        ]
        assert methods.count("thread/start") == 1
        assert methods.count("turn/start") == 1
        assert observations == ["thr-1"]
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_product_runner_records_guard_refusal_as_not_started(tmp_path: Path) -> None:
    env = build_codex_env(tmp_path)
    try:
        env.scenario_path.write_text(
            json.dumps(
                {
                    "rate_limits": {
                        "rateLimits": {
                            "planType": "plus",
                            "primary": {"usedPercent": 90, "windowDurationMins": 300},
                            "credits": {"hasCredits": False, "unlimited": False},
                            "rateLimitReachedType": None,
                        },
                        "ordinaryUsageAllowed": True,
                        "accountId": "fake-account",
                    }
                }
            ),
            encoding="utf-8",
        )
        key = await env.runner.submit(
            task_id="task.codex-guard-refusal",
            goal="Must not start a model turn.",
            acceptance_criteria=("The fresh guard snapshot blocks dispatch.",),
            snapshot_id="snapshot.codex-runner",
        )

        await env.runner.run(key)

        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        stored = env.execution_store.get_run_bundle(scope)
        assert stored is not None
        assert len(stored.bundle.attempts) == 1
        assert stored.bundle.attempts[0].outcome == "FAILED"
        invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result is not None and result.error is not None
        assert result.error.kind == "NOT_STARTED"
        methods = [
            json.loads(line).get("method") for line in env.received_log.read_text().splitlines()
        ]
        assert methods.count("account/rateLimits/read") == 2
        assert "thread/start" not in methods and "turn/start" not in methods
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


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_unpinned_developer_candidate_is_refused_before_quota_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_codex_env(tmp_path, role_definition=developer_role())
    observed: list[str] = []

    async def available(profile_id: str) -> QuotaReading:
        observed.append(profile_id)
        return reading()

    monkeypatch.setattr(env.runner, "_observer", available)
    key = await env.runner.submit(
        task_id="task.developer-unpinned",
        goal="Must not observe quota.",
        acceptance_criteria=("Quota is not observed for an unpinned Developer Agent.",),
        snapshot_id="snapshot.codex-runner",
    )

    with pytest.raises(CodexRoleEnforcementUnavailableError):
        await env.runner.run(key)

    assert observed == []
