from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from codex_runner_support import PROJECT, CodexRunnerEnv, build_codex_env
from developer_codex_support import build_developer_codex_env
from product_runner_support import NOW

from agent_harness.contracts import AttemptRecord, ProviderExecutionRequest, RunScope
from agent_harness.core.product_runner_types import AdapterContext
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.base import ActionPolicyDecision
from agent_harness.providers.codex.adapter import (
    CodexAppServerAdapter,
    CodexRoleEnforcementUnavailableError,
)
from agent_harness.providers.codex.identity import IDENTITY
from agent_harness.roles import developer_role
from agent_harness.state import TaskKey


def _context(env: CodexRunnerEnv, resolver: Callable[[str], Path] | None = None) -> AdapterContext:
    snapshot = env.snapshot
    agent = snapshot.agents[0]
    profile = snapshot.profiles[0]
    return AdapterContext(
        task_key=TaskKey(project_id=PROJECT, task_id="task.direct"),
        agent=agent,
        profile=profile,
        workspace_resolver=resolver or (lambda ref: env.base / "workspace"),
        snapshot=snapshot,
    )


def _request_attempt(env: CodexRunnerEnv) -> tuple[ProviderExecutionRequest, AttemptRecord]:
    snapshot = env.snapshot
    agent = snapshot.agents[0]
    scope = RunScope(project_id=PROJECT, task_id="task.direct", run_id="run.1")
    request = ProviderExecutionRequest(
        request_id="request.direct",
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        step_id="step.1",
        attempt_id="attempt.1",
        agent_id=agent.agent_id,
        profile_id=agent.profile_id,
        provider=IDENTITY,
        instructions="Use only the provided mediated tools.",
        workspace_ref=snapshot.project.workspace_ref,
        timeout_seconds=20,
    )
    attempt = AttemptRecord(
        attempt_id=request.attempt_id,
        scope=scope,
        step_id=request.step_id,
        agent_id=agent.agent_id,
        provider_id=IDENTITY.provider_id,
        profile_id=agent.profile_id,
        attempt_number=1,
        outcome="PENDING",
        created_at=NOW,
        updated_at=NOW,
    )
    return request, attempt


@pytest.mark.parametrize("mutated", [False, True])
def test_runner_factory_admits_only_exact_approved_developer_source(
    tmp_path: Path, mutated: bool
) -> None:
    role = developer_role()
    if mutated:
        role = role.model_copy(update={"base_instructions": "Mutated source."})
    env = build_codex_env(
        tmp_path,
        role_definition=role,
        developer_control_enabled=True,
        developer_file_policy=WorkspaceFilePolicy(read_prefixes=("src",)),
    )
    if mutated:
        with pytest.raises(CodexRoleEnforcementUnavailableError):
            env.runner._adapter_factory(_context(env))
    else:
        adapter = cast(CodexAppServerAdapter, env.runner._adapter_factory(_context(env)))
        assert adapter._settings.developer_control is not None


@pytest.mark.parametrize("revision", [2, 17])
def test_runner_factory_refuses_unapproved_developer_revision(
    tmp_path: Path, revision: int
) -> None:
    env = build_developer_codex_env(tmp_path, files=WorkspaceFilePolicy(read_prefixes=("src",)))
    role = developer_role().model_copy(update={"revision": revision})
    agent = env.snapshot.agents[0].model_copy(update={"role_revision": revision})
    snapshot = env.snapshot.model_copy(update={"roles": (role,), "agents": (agent,)})
    context = replace(_context(env), agent=agent, snapshot=snapshot)
    with pytest.raises(CodexRoleEnforcementUnavailableError):
        env.runner._adapter_factory(context)


@pytest.mark.parametrize("policy_pin", [None, "0" * 64])
def test_runner_factory_refuses_missing_or_mismatched_developer_policy_pin_before_adapter(
    tmp_path: Path, policy_pin: str | None
) -> None:
    env = build_developer_codex_env(tmp_path, files=WorkspaceFilePolicy(read_prefixes=("src",)))
    snapshot = env.snapshot.model_copy(update={"developer_tool_policy_sha256": policy_pin})
    context = replace(_context(env), snapshot=snapshot)

    with pytest.raises(CodexRoleEnforcementUnavailableError):
        env.runner._adapter_factory(context)

    assert not env.received_log.exists()
    binding_root = env.state_root / "developer-bindings"
    assert tuple(binding_root.iterdir()) == ()


@pytest.mark.asyncio
async def test_direct_adapter_requires_readable_action_journal_before_workspace_resolution(
    tmp_path: Path,
) -> None:
    env = build_developer_codex_env(tmp_path, files=WorkspaceFilePolicy(read_prefixes=("src",)))
    resolved: list[str] = []

    def record_resolution(ref: str) -> Path:
        resolved.append(ref)
        return Path("/missing")

    context = _context(env, record_resolution)
    adapter = cast(CodexAppServerAdapter, env.runner._adapter_factory(context))
    request, attempt = _request_attempt(env)

    async def allow(_: object) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="must not bypass the Developer gate")

    with pytest.raises(CodexRoleEnforcementUnavailableError) as refused:
        await adapter.execute(
            request,
            env.snapshot,
            attempt,
            authorizer=allow,
        )
    assert refused.value.code == "ROLE_ENFORCEMENT_UNAVAILABLE"
    assert resolved == []
    assert not env.received_log.exists()
