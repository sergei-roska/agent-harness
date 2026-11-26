from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest
from codex_runner_support import PROJECT
from developer_codex_support import build_developer_codex_env
from product_runner_support import reading
from scope_support import USER_MANAGER_AVAILABLE, stop_units

from agent_harness.contracts import RunScope
from agent_harness.contracts.execution import ActionRecord
from agent_harness.core.command_sandbox import CommandSpec
from agent_harness.core.developer_tools import DeveloperToolResult, DeveloperTools
from agent_harness.core.product_runner_types import AdapterContext, QuotaReading, RunnerRefused
from agent_harness.core.workspace_files import WorkspaceFilePolicy, WorkspaceFiles
from agent_harness.core.workspaces import workspace_ref
from agent_harness.providers.base import ActionPolicyDecision
from agent_harness.providers.codex.adapter import CodexAppServerAdapter


def _developer_turn() -> dict[str, object]:
    return {
        "effective": {
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
            "sandbox": {"type": "readOnly", "networkAccess": False},
        },
        "turn": [
            {
                "op": "server_request",
                "id": "native-approval-request",
                "method": "item/commandExecution/requestApproval",
                "params": {
                    "itemId": "native-command-item",
                    "kind": "command",
                    "command": "write native-marker.txt",
                    "cwd": "{cwd}",
                    "reason": "This native request must remain declined.",
                },
            },
            {
                "op": "await_reply",
                "id": "native-approval-request",
                "write_on_accept": {"path": "native-marker.txt", "text": "unsafe"},
            },
            {
                "op": "server_request",
                "id": "tool-mkdir-request",
                "method": "item/tool/call",
                "params": {
                    "itemId": "tool-mkdir-item",
                    "callId": "tool-mkdir-call",
                    "tool": "harness_mkdir",
                    "arguments": {"path": "src"},
                },
            },
            {"op": "await_reply", "id": "tool-mkdir-request"},
            {
                "op": "server_request",
                "id": "tool-write-request",
                "method": "item/tool/call",
                "params": {
                    "itemId": "tool-write-item",
                    "callId": "tool-write-call",
                    "tool": "harness_write_file",
                    "arguments": {"path": "src/result.txt", "content": "controlled\n"},
                },
            },
            {"op": "await_reply", "id": "tool-write-request"},
            {
                "op": "server_request",
                "id": "tool-write-duplicate-request",
                "method": "item/tool/call",
                "params": {
                    "itemId": "tool-write-item",
                    "callId": "tool-write-call",
                    "tool": "harness_write_file",
                    "arguments": {"path": "src/result.txt", "content": "controlled\n"},
                },
            },
            {"op": "await_reply", "id": "tool-write-duplicate-request"},
            {
                "op": "server_request",
                "id": "tool-write-changed-request",
                "method": "item/tool/call",
                "params": {
                    "itemId": "tool-write-item",
                    "callId": "tool-write-call",
                    "tool": "harness_write_file",
                    "arguments": {"path": "src/result.txt", "content": "changed"},
                },
            },
            {"op": "await_reply", "id": "tool-write-changed-request"},
            {
                "op": "server_request",
                "id": "tool-command-request",
                "method": "item/tool/call",
                "params": {
                    "itemId": "tool-command-item",
                    "callId": "tool-command-call",
                    "tool": "harness_run_command",
                    "arguments": {"command_id": "check"},
                },
            },
            {"op": "await_reply", "id": "tool-command-request"},
            {"op": "complete", "status": "completed"},
        ],
    }


def _without_tool_item_ids(scenario: dict[str, object]) -> dict[str, object]:
    """Current CLI shape: item/tool/call carries callId and a null namespace, no itemId."""
    for step in scenario["turn"]:  # type: ignore[attr-defined]
        if step.get("method") == "item/tool/call":
            step["params"].pop("itemId")
            step["params"]["namespace"] = None
    return scenario


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
@pytest.mark.parametrize("tool_item_ids", [True, False], ids=["with-item-id", "without-item-id"])
async def test_product_runner_uses_journaled_file_and_sandbox_command_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_item_ids: bool
) -> None:
    python = Path(os.path.realpath("/usr/bin/python3"))
    command = CommandSpec(
        command_id="check",
        executable=python,
        arguments=("-c", "print('offline command accepted')"),
        working_directory=Path("/workspace"),
        runtime_roots=(Path("/usr"),),
    )
    env = build_developer_codex_env(
        tmp_path,
        files=WorkspaceFilePolicy(
            read_prefixes=("src",),
            write_prefixes=("src",),
            protected_write_paths=("README.md",),
        ),
        commands=(command,),
    )
    scenario = _developer_turn() if tool_item_ids else _without_tool_item_ids(_developer_turn())
    env.scenario_path.write_text(json.dumps(scenario), encoding="utf-8")

    async def available(profile_id: str) -> QuotaReading:
        assert profile_id == env.profile_id
        return reading()

    monkeypatch.setattr(env.runner, "_observer", available)
    authorizer_calls: list[object] = []

    async def allow(intent: object) -> ActionPolicyDecision:
        authorizer_calls.append(intent)
        return ActionPolicyDecision(allowed=True, reason="test supplied ALLOW")

    monkeypatch.setattr(env.runner, "_authorizer", allow)
    key = await env.runner.submit(
        task_id="task.developer-mediated",
        goal="Write and validate the requested source change using mediated tools.",
        acceptance_criteria=("src/result.txt contains controlled.",),
        snapshot_id="snapshot.codex-runner",
    )
    try:
        outcome = await env.runner.run(key)

        assert outcome.status == "WAITING_FOR_APPROVAL"
        workspace = env.workspaces.resolve(workspace_ref(key.task_id))
        assert (workspace / "src/result.txt").read_text(encoding="utf-8") == "controlled\n"
        assert not (workspace / "native-marker.txt").exists()
        assert authorizer_calls == []
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        stored = env.execution_store.get_run_bundle(scope)
        assert stored is not None
        assert [(action.intent.operation, action.outcome) for action in stored.bundle.actions] == [
            ("codex.command_execution.approve", "FAILED"),
            ("harness.tool.v1.harness_mkdir", "SUCCEEDED"),
            ("harness.tool.v1.harness_write_file", "SUCCEEDED"),
            ("harness.tool.v1.harness_run_command", "SUCCEEDED"),
        ]
        invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None and invocation.receipt is not None
        response = invocation.receipt.response
        assert response.exchange.result is not None
        assert response.exchange.result.outcome == "SUCCEEDED"
        assert [action.intent.operation for action in response.actions] == [
            "codex.command_execution.approve",
            "harness.tool.v1.harness_mkdir",
            "harness.tool.v1.harness_write_file",
            "harness.tool.v1.harness_run_command",
        ]
        entries = env.invocation_store.get_live_actions_for_attempt(scope, "attempt.1.1")
        assert [entry.kind for entry in entries] == [
            "INTENT",
            "DECISION",
            "INTENT",
            "INTENT",
            "INTENT",
        ]
        assert entries[1].decision is not None and not entries[1].decision.allowed
        review = await env.runner.record_review(key, decision="APPROVED", actor_id="user.owner")
        assert review.task_state == "COMPLETED"
        task = env.task_store.get_task(key)
        assert task is not None and task.task.state == "COMPLETED"
        methods = [json.loads(line) for line in env.received_log.read_text().splitlines()]
        thread_start = next(item for item in methods if item.get("method") == "thread/start")
        assert thread_start["params"]["sandbox"] == "read-only"
        assert [tool["name"] for tool in thread_start["params"]["dynamicTools"]] == [
            "harness_list_files",
            "harness_read_file",
            "harness_write_file",
            "harness_replace_in_file",
            "harness_mkdir",
            "harness_run_command",
        ]
        changed_reply = next(
            item for item in methods if item.get("id") == "tool-write-changed-request"
        )
        assert changed_reply["result"]["success"] is False
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_ambiguous_dynamic_action_cannot_reach_review_or_task_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_developer_codex_env(
        tmp_path,
        files=WorkspaceFilePolicy(write_prefixes=("src",)),
    )
    env.scenario_path.write_text(
        json.dumps(
            {
                "effective": {
                    "approvalPolicy": "on-request",
                    "approvalsReviewer": "user",
                    "sandbox": {"type": "readOnly", "networkAccess": False},
                },
                "turn": [
                    {
                        "op": "server_request",
                        "id": "mkdir-request",
                        "method": "item/tool/call",
                        "params": {
                            "itemId": "mkdir-item",
                            "callId": "mkdir-call",
                            "tool": "harness_mkdir",
                            "arguments": {"path": "src"},
                        },
                    },
                    {"op": "await_reply", "id": "mkdir-request"},
                    {
                        "op": "server_request",
                        "id": "write-request",
                        "method": "item/tool/call",
                        "params": {
                            "itemId": "write-item",
                            "callId": "write-call",
                            "tool": "harness_write_file",
                            "arguments": {"path": "src/result.txt", "content": "written"},
                        },
                    },
                    {"op": "await_reply", "id": "write-request"},
                    {"op": "complete", "status": "completed"},
                ],
            }
        ),
        encoding="utf-8",
    )
    original = DeveloperTools.perform

    async def ambiguous_after_write(
        self: DeveloperTools, call_id: str, tool_name: str, arguments: object
    ) -> DeveloperToolResult:
        result = await original(self, call_id, tool_name, arguments)
        if tool_name != "harness_write_file" or result.action is None:
            return result
        action = ActionRecord(
            intent=result.action.intent,
            outcome="UNKNOWN",
            created_at=result.action.created_at,
            updated_at=result.action.updated_at,
            dispatched_at=result.action.dispatched_at,
        )
        return DeveloperToolResult(False, "write outcome is ambiguous", action, ambiguous=True)

    monkeypatch.setattr(DeveloperTools, "perform", ambiguous_after_write)

    async def available(profile_id: str) -> QuotaReading:
        assert profile_id == env.profile_id
        return reading()

    monkeypatch.setattr(env.runner, "_observer", available)
    key = await env.runner.submit(
        task_id="task.developer-unknown",
        goal="Run one mediated write with an ambiguous outcome.",
        acceptance_criteria=("Unknown effects cannot be approved.",),
        snapshot_id="snapshot.codex-runner",
    )
    try:
        outcome = await env.runner.run(key)
        assert outcome.status != "WAITING_FOR_APPROVAL"
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result is not None
        assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
        task = env.task_store.get_task(key)
        assert task is not None and task.task.state != "COMPLETED"
        with pytest.raises(RunnerRefused, match="not waiting for a review"):
            await env.runner.record_review(key, decision="APPROVED", actor_id="user.owner")
    finally:
        stop_units(env.profile_id)


@pytest.mark.asyncio
@pytest.mark.skipif(not USER_MANAGER_AVAILABLE, reason="no disposable systemd user manager")
async def test_cancelled_slow_tool_call_finishes_unknown_after_callback_drain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = build_developer_codex_env(
        tmp_path,
        files=WorkspaceFilePolicy(write_prefixes=("src",)),
    )
    env.scenario_path.write_text(
        json.dumps(
            {
                "effective": {
                    "approvalPolicy": "on-request",
                    "approvalsReviewer": "user",
                    "sandbox": {"type": "readOnly", "networkAccess": False},
                },
                "turn": [
                    {
                        "op": "server_request",
                        "id": "slow-mkdir-request",
                        "method": "item/tool/call",
                        "params": {
                            "itemId": "slow-mkdir-item",
                            "callId": "slow-mkdir-call",
                            "tool": "harness_mkdir",
                            "arguments": {"path": "src"},
                        },
                    },
                    {"op": "await_reply", "id": "slow-mkdir-request"},
                    {
                        "op": "server_request",
                        "id": "slow-write-request",
                        "method": "item/tool/call",
                        "params": {
                            "itemId": "slow-write-item",
                            "callId": "slow-write-call",
                            "tool": "harness_write_file",
                            "arguments": {"path": "src/result.txt", "content": "written"},
                        },
                    },
                    {"op": "await_reply", "id": "slow-write-request", "timeout": 1},
                    {"op": "complete", "status": "completed"},
                ],
            }
        ),
        encoding="utf-8",
    )
    original_factory = env.runner._adapter_factory

    def short_request_timeout(context: AdapterContext) -> CodexAppServerAdapter:
        adapter = original_factory(context)
        assert isinstance(adapter, CodexAppServerAdapter)
        limits = replace(adapter._settings.client_limits, server_request_timeout=0.05)
        adapter._settings = replace(adapter._settings, client_limits=limits)
        return adapter

    monkeypatch.setattr(env.runner, "_adapter_factory", short_request_timeout)
    original_write = WorkspaceFiles.write_bytes

    def slow_write(
        self: WorkspaceFiles,
        path: str,
        data: bytes,
        *,
        expected_sha256: str | None,
    ) -> str:
        time.sleep(0.2)
        return original_write(self, path, data, expected_sha256=expected_sha256)

    monkeypatch.setattr(WorkspaceFiles, "write_bytes", slow_write)

    async def available(profile_id: str) -> QuotaReading:
        assert profile_id == env.profile_id
        return reading()

    monkeypatch.setattr(env.runner, "_observer", available)
    key = await env.runner.submit(
        task_id="task.developer-cancelled-tool",
        goal="Write one file using the controlled tool.",
        acceptance_criteria=("The outcome is journaled.",),
        snapshot_id="snapshot.codex-runner",
    )
    try:
        outcome = await env.runner.run(key)
        workspace = env.workspaces.resolve(workspace_ref(key.task_id))
        assert (workspace / "src/result.txt").read_text(encoding="utf-8") == "written"
        assert outcome.status != "WAITING_FOR_APPROVAL"
        scope = RunScope(project_id=PROJECT, task_id=key.task_id, run_id="run.1")
        invocation = env.invocation_store.get_invocation_for_attempt(scope, "attempt.1.1")
        assert invocation is not None and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result is not None
        assert result.outcome == "UNKNOWN" and result.effects == "UNKNOWN"
        task = env.task_store.get_task(key)
        assert task is not None and task.task.state != "COMPLETED"
        with pytest.raises(RunnerRefused, match="not waiting for a review"):
            await env.runner.record_review(key, decision="APPROVED", actor_id="user.owner")
    finally:
        stop_units(env.profile_id)
