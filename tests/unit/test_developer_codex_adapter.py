from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from codex_runner_support import AGENT, PROJECT, CodexRunnerEnv, build_codex_env
from developer_codex_support import build_developer_codex_env
from product_runner_support import NOW
from test_developer_tools import MemoryJournal

from agent_harness.contracts import AttemptRecord, ProviderExecutionRequest, RunScope
from agent_harness.core.developer_tools import DeveloperToolResult
from agent_harness.core.product_runner_types import AdapterContext
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.base import ActionAuthorizer, ActionPolicyDecision
from agent_harness.providers.codex.adapter import (
    CodexAppServerAdapter,
    CodexRoleEnforcementUnavailableError,
    _Outcome,
    _Session,
)
from agent_harness.providers.codex.identity import IDENTITY
from agent_harness.providers.codex.jsonrpc import JsonRpcRequest
from agent_harness.providers.codex.method_policy import check_outgoing_developer_mediated
from agent_harness.roles import developer_role, reviewer_tester_role
from agent_harness.state import TaskKey


def _context(env: CodexRunnerEnv, resolver: Callable[[str], Path] | None = None) -> AdapterContext:
    snapshot = env.snapshot
    agent = next(item for item in snapshot.agents if item.agent_id == AGENT)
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
    agent = next(item for item in snapshot.agents if item.agent_id == AGENT)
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


@pytest.mark.parametrize("role", ["unknown", "reviewer"])
def test_runner_factory_refuses_unenforceable_roles(tmp_path: Path, role: str) -> None:
    role_definition = reviewer_tester_role() if role == "reviewer" else None
    # An unknown Role is refused where Developer control is configured (the live composition).
    env = build_codex_env(
        tmp_path, role_definition=role_definition, developer_control_enabled=role == "unknown"
    )
    context = _context(env)
    with pytest.raises(CodexRoleEnforcementUnavailableError) as refused:
        env.runner._adapter_factory(context)
    assert refused.value.role_id == context.agent.role_id
    assert not env.received_log.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("read_only", [False, True], ids=["developer", "reviewer"])
async def test_mediated_tool_cancellation_marks_only_active_developer_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_only: bool
) -> None:
    env = build_developer_codex_env(tmp_path)
    adapter = cast(CodexAppServerAdapter, env.runner._adapter_factory(_context(env)))
    control = adapter._settings.developer_control
    assert control is not None
    request, _ = _request_attempt(env)
    session = _Session(request, developer_policy=control.policies[0], read_only=read_only)
    entered = asyncio.Event()

    async def handle(*_: object) -> None:
        entered.set()
        await asyncio.Future[None]()

    monkeypatch.setattr(adapter, "_handle_server_request", handle)
    handler = adapter._make_handler(session, None)
    call = JsonRpcRequest(id="tool", method="item/tool/call", params={})

    async with session.mediated_request_lock:
        queued = asyncio.create_task(handler(call))
        await asyncio.sleep(0)
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
    assert not entered.is_set()
    assert not session.developer_ambiguous

    active = asyncio.create_task(handler(call))
    await asyncio.sleep(0)
    active.cancel()
    with pytest.raises(asyncio.CancelledError):
        await active
    assert entered.is_set()
    assert session.developer_ambiguous is (not read_only)


@pytest.mark.asyncio
async def test_reviewer_mediates_tools_without_marking_ambiguous_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_codex_env(
        tmp_path,
        role_definition=reviewer_tester_role(),
        developer_control_enabled=True,
        developer_file_policy=WorkspaceFilePolicy(read_prefixes=("src",), write_prefixes=("src",)),
    )
    workspace = env.base / "workspace"
    workspace.mkdir(mode=0o700)
    (workspace / "src").mkdir(mode=0o700)
    context = _context(env)
    adapter = cast(CodexAppServerAdapter, env.runner._adapter_factory(context))
    request, attempt = _request_attempt(env)
    journal = MemoryJournal()

    async def call(method: str, params: dict[str, Any]) -> dict[str, object]:
        assert method == "thread/start"
        assert params["sandbox"] == "read-only"
        assert [tool["name"] for tool in params["dynamicTools"]] == [
            "harness_list_files",
            "harness_read_file",
            "harness_run_command",
        ]
        assert check_outgoing_developer_mediated(method, params, read_only=True).allowed
        return {
            "thread": {"id": "thread-review"},
            "cwd": str(workspace),
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
            "sandbox": {"type": "readOnly", "networkAccess": False},
        }

    async def drive(session: _Session, path: Path, authorizer: ActionAuthorizer | None) -> _Outcome:
        await adapter._start_thread(session, cast(Any, SimpleNamespace(call=call)), path)
        session.turn_id = "turn-review"
        session.started_at = session.now()
        handler = adapter._make_handler(session, authorizer)
        reply = await handler(
            JsonRpcRequest(
                id="write",
                method="item/tool/call",
                params={
                    "threadId": session.thread_id,
                    "turnId": session.turn_id,
                    "callId": "write",
                    "tool": "harness_write_file",
                    "arguments": {"path": "src/result.txt", "content": "forbidden"},
                },
            )
        )
        assert not reply["success"]
        assert reply["contentItems"][0]["text"] == (
            "workspace mutations are disabled in read-only sessions"
        )

        assert session.developer_tools is not None
        result = DeveloperToolResult(False, "command interrupted", ambiguous=True)
        monkeypatch.setattr(session.developer_tools, "perform", AsyncMock(return_value=result))
        reply = await handler(
            JsonRpcRequest(
                id="command",
                method="item/tool/call",
                params={
                    "threadId": session.thread_id,
                    "turnId": session.turn_id,
                    "callId": "command",
                    "tool": "harness_run_command",
                    "arguments": {"command_id": "test.run"},
                },
            )
        )
        assert not reply["success"]
        assert reply["contentItems"][0]["text"] == "command interrupted"
        assert not session.developer_ambiguous
        return _Outcome("SUCCEEDED")

    monkeypatch.setattr(adapter, "_drive_inner", drive)
    result = await adapter.execute(request, env.snapshot, attempt, action_journal=journal)
    assert result.exchange.result.outcome == "SUCCEEDED"
    assert result.actions == ()
    assert journal.entries == []
    assert not (workspace / "src" / "result.txt").exists()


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
