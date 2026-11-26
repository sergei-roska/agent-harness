from __future__ import annotations

import json
import os
from pathlib import Path
from typing import cast

import pytest

from agent_harness.providers.codex import method_policy as mp
from agent_harness.providers.codex.developer_tools_protocol import developer_tool_definitions

RATE_OK = {"supportsLunaReserve": False, "excludeResetCreditDetails": True}


@pytest.mark.parametrize(
    "method,params",
    [
        ("initialize", {"clientInfo": {"name": "h", "version": "1"}}),
        ("thread/start", {"allowProviderModelFallback": False}),
        ("thread/resume", {"threadId": "t"}),
        ("thread/resume", {"threadId": "t", "excludeTurns": True}),
        ("thread/read", {"threadId": "t"}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": "x"}]}),
        ("turn/interrupt", {"threadId": "t", "turnId": "u"}),
        ("account/read", None),
        ("account/rateLimits/read", RATE_OK),
        ("config/read", {"includeLayers": True}),
        ("config/read", None),
        ("initialized", None),
    ],
)
def test_allowed(method: str, params: dict[str, object] | None) -> None:
    decision = mp.check_outgoing(method, params)
    assert decision.allowed, decision.reason


@pytest.mark.parametrize(
    "method",
    [
        "account/rateLimitResetCredit/consume",
        "account/login/start",
        "account/login/cancel",
        "accountSession/switch",
        "review/start",
        "plugin/install",
        "plugin/list",
        "mcpServer/tool/call",
        "mcpServer/oauth/login",
        "skills/list",
        "hooks/list",
        "fs/readFile",
        "fs/writeFile",
        "command/exec",
        "process/spawn",
        "config/batchWrite",
        "config/value/write",
        "config/mcpServer/reload",
        "thread/fork",
        "thread/shellCommand",
        "account/usage/read",
        "accountSession/list",
        "thread/archive",
        "unknown/method",
        "",
    ],
)
def test_denied(method: str) -> None:
    decision = mp.check_outgoing(method, {})
    assert not decision.allowed


def test_non_string_method_and_non_mapping_params_are_denied() -> None:
    assert not mp.check_outgoing(None).allowed
    assert not mp.check_outgoing(5).allowed
    assert not mp.check_outgoing("thread/start", ["x"]).allowed  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "method",
    [
        *mp.DENIED_CLIENT_METHODS,
        "plugin/install",
        "mcpServer/tool/call",
        "skills/list",
        "hooks/list",
        "fs/readFile",
        "command/exec",
        "process/spawn",
        "config/batchWrite",
    ],
)
def test_denylist_wins_even_if_allowlist_is_extended(
    method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mp, "ALLOWED_CLIENT_REQUESTS", mp.ALLOWED_CLIENT_REQUESTS | {method})
    assert not mp.check_outgoing(method, {}).allowed


def test_config_read_is_the_only_config_exemption() -> None:
    assert mp.check_outgoing("config/read", {}).allowed
    assert not mp.check_outgoing("config/readAll", {}).allowed
    assert not mp.check_outgoing("config/value/write", {}).allowed


FB = {"allowProviderModelFallback": False}
INIT = {"clientInfo": {"name": "h", "version": "1"}}
TXT = [{"type": "text", "text": "x"}]


@pytest.mark.parametrize("params", [None, {}, {"model": "m"}, {"cwd": "/w"}])
def test_thread_start_requires_explicit_fallback_false(params: dict[str, object] | None) -> None:
    assert not mp.check_outgoing("thread/start", params).allowed


@pytest.mark.parametrize("value", [True, None, "false", 0, 1])
def test_thread_start_fallback_must_be_false(value: object) -> None:
    assert not mp.check_outgoing("thread/start", {"allowProviderModelFallback": value}).allowed


def test_thread_resume_has_no_fallback_field() -> None:
    assert mp.check_outgoing("thread/resume", {"threadId": "t"}).allowed
    assert not mp.check_outgoing(
        "thread/resume", {"threadId": "t", "allowProviderModelFallback": False}
    ).allowed


@pytest.mark.parametrize(
    "params",
    [
        None,
        {},
        {"supportsLunaReserve": False},
        {"excludeResetCreditDetails": True},
        {"supportsLunaReserve": True, "excludeResetCreditDetails": True},
        {"supportsLunaReserve": False, "excludeResetCreditDetails": False},
        {"supportsLunaReserve": 0, "excludeResetCreditDetails": 1},
        {**RATE_OK, "extra": 1},
    ],
)
def test_rate_limit_read_requires_exactly_both_guards(params: dict[str, object] | None) -> None:
    assert not mp.check_outgoing("account/rateLimits/read", params).allowed


# Each case was a confirmed bypass of the earlier value-denylist.
@pytest.mark.parametrize(
    "method,params",
    [
        ("thread/start", {**FB, "config": {"sandbox_mode": "danger-full-access"}}),
        ("thread/start", {**FB, "config": {"mcp_servers": {"x": {"command": "/bin/sh"}}}}),
        ("thread/start", {**FB, "config": {"model_provider": "paid"}}),
        ("thread/start", {**FB, "config": None}),
        ("thread/start", {**FB, "config": {}}),
        ("thread/start", {**FB, "permissions": "profile"}),
        ("thread/start", {**FB, "permissions": None}),
        ("thread/start", {**FB, "modelProvider": "paid"}),
        ("thread/start", {**FB, "modelProvider": None}),
        ("thread/start", {**FB, "serviceTier": "priority"}),
        ("thread/start", {**FB, "profile": "p"}),
        ("thread/start", {**FB, "approvalPolicy": {"granular": {}}}),
        ("thread/start", {**FB, "approvalPolicy": "never"}),
        ("thread/start", {**FB, "approvalPolicy": None}),
        ("thread/start", {**FB, "sandbox": "danger-full-access"}),
        ("thread/start", {**FB, "sandbox": None}),
        ("thread/start", {**FB, "approvalsReviewer": "auto_review"}),
        ("thread/start", {**FB, "approvalsReviewer": None}),
        ("thread/start", {**FB, "cwd": "relative/dir"}),
        ("thread/start", {**FB, "cwd": None}),
        ("thread/start", {**FB, "model": None}),
        ("thread/start", {**FB, "model": 5}),
        ("thread/start", {**FB, "ephemeral": "yes"}),
        ("thread/start", {**FB, "dynamicTools": []}),
        ("thread/start", {**FB, "runtimeWorkspaceRoots": ["/"]}),
        ("thread/start", {**FB, "unknownKey": 1}),
        ("thread/resume", {"threadId": "t", "path": "/home/u/.codex/sessions/x"}),
        ("thread/resume", {"threadId": "t", "path": None}),
        ("thread/resume", {"threadId": "t", "history": []}),
        ("thread/resume", {"threadId": "t", "config": {}}),
        ("thread/resume", {"threadId": "t", "permissions": "p"}),
        ("thread/resume", {"threadId": "t", "modelProvider": "paid"}),
        ("thread/resume", {"threadId": "t", "serviceTier": "priority"}),
        ("thread/resume", {"threadId": "t", "sandbox": "danger-full-access"}),
        ("thread/resume", {"threadId": "t", "approvalPolicy": "never"}),
        ("thread/resume", {"threadId": "t", "approvalsReviewer": "auto_review"}),
        ("thread/resume", {}),
        ("thread/resume", {"threadId": None}),
        ("thread/resume", {"threadId": "t", "excludeTurns": "yes"}),
        ("thread/resume", {"threadId": "t", "excludeTurns": 1}),
        ("thread/resume", {"threadId": "t", "excludeTurns": None}),
        (
            "turn/start",
            {"threadId": "t", "input": TXT, "sandboxPolicy": {"type": "dangerFullAccess"}},
        ),
        (
            "turn/start",
            {"threadId": "t", "input": TXT, "sandboxPolicy": {"type": "externalSandbox"}},
        ),
        (
            "turn/start",
            {
                "threadId": "t",
                "input": TXT,
                "sandboxPolicy": {"type": "workspaceWrite", "networkAccess": True},
            },
        ),
        ("turn/start", {"threadId": "t", "input": TXT, "approvalPolicy": "on-request"}),
        ("turn/start", {"threadId": "t", "input": TXT, "approvalPolicy": "never"}),
        ("turn/start", {"threadId": "t", "input": TXT, "approvalsReviewer": "user"}),
        ("turn/start", {"threadId": "t", "input": TXT, "model": "m"}),
        ("turn/start", {"threadId": "t", "input": TXT, "effort": "high"}),
        ("turn/start", {"threadId": "t", "input": TXT, "cwd": "/w"}),
        ("turn/start", {"threadId": "t", "input": TXT, "serviceTier": "priority"}),
        ("turn/start", {"threadId": "t", "input": TXT, "serviceTierForTurn": "priority"}),
        ("turn/start", {"threadId": "t", "input": TXT, "permissions": "p"}),
        ("turn/start", {"threadId": "t", "input": TXT, "collaborationMode": {}}),
        ("turn/start", {"threadId": "t", "input": TXT, "cyberAccessProgram": "x"}),
        ("turn/start", {"threadId": "t", "input": TXT, "outputSchema": {}}),
        ("turn/start", {"threadId": "t"}),
        ("turn/start", {"input": []}),
        ("turn/start", {"threadId": "t", "input": "text"}),
        ("turn/start", {"threadId": "t", "input": []}),
        ("turn/start", {"threadId": "t", "input": None}),
        ("turn/start", {"threadId": "t", "input": ["text"]}),
        ("turn/start", {"threadId": "t", "input": [None]}),
        ("turn/start", {"threadId": "t", "input": [[]]}),
        ("turn/start", {"threadId": "t", "input": {"type": "text", "text": "x"}}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text"}]}),
        ("turn/start", {"threadId": "t", "input": [{"text": "x"}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": ""}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": None}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": 5}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "Text", "text": "x"}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": "x", "extra": 1}]}),
        (
            "turn/start",
            {"threadId": "t", "input": [{"type": "text", "text": "x", "text_elements": [{}]}]},
        ),
        (
            "turn/start",
            {"threadId": "t", "input": [{"type": "text", "text": "x", "text_elements": None}]},
        ),
        (
            "turn/start",
            {"threadId": "t", "input": [{"type": "text", "text": "x", "path": "/etc/passwd"}]},
        ),
        (
            "turn/start",
            {
                "threadId": "t",
                "input": [
                    {"type": "text", "text": "ok"},
                    {"type": "skill", "name": "s", "path": "/home/u/.codex/skills/s"},
                ],
            },
        ),
        (
            "turn/start",
            {"threadId": "t", "input": [{"type": "skill", "name": "s", "path": "/home/u/s"}]},
        ),
        (
            "turn/start",
            {"threadId": "t", "input": [{"type": "mention", "name": "app", "path": "app://x"}]},
        ),
        (
            "turn/start",
            {
                "threadId": "t",
                "input": [{"type": "localImage", "path": "/home/u/.codex/auth.json"}],
            },
        ),
        (
            "turn/start",
            {
                "threadId": "t",
                "input": [{"type": "localAudio", "path": "/home/u/.codex/auth.json"}],
            },
        ),
        ("turn/start", {"threadId": "t", "input": [{"type": "image", "url": "http://x/y.png"}]}),
        ("turn/start", {"threadId": "t", "input": [{"type": "audio", "url": "http://x/y.wav"}]}),
        ("turn/start", None),
        ("turn/interrupt", {"threadId": "t"}),
        ("turn/interrupt", {"threadId": "t", "turnId": "u", "extra": 1}),
        ("thread/read", {}),
        ("thread/read", {"threadId": "t", "includeTurns": "x"}),
        ("thread/read", {"threadId": "t", "path": "/x"}),
        ("account/read", {"refreshToken": True}),
        ("account/read", {"refreshToken": None}),
        ("account/read", {"other": 1}),
        ("config/read", {"includeLayers": 1}),
        ("config/read", {"cwd": "rel"}),
        ("config/read", {"other": 1}),
        ("initialize", None),
        ("initialize", {}),
        ("initialize", {"clientInfo": {"name": "h"}}),
        ("initialize", {"clientInfo": {"name": "h", "version": "1", "x": 1}}),
        ("initialize", {**INIT, "capabilities": {"experimentalApi": True}}),
        ("initialize", {**INIT, "capabilities": {"extensions": {}}}),
        ("initialize", {**INIT, "capabilities": {"optOutNotificationMethods": []}}),
        ("initialize", {**INIT, "capabilities": None}),
        ("initialize", {**INIT, "other": 1}),
    ],
)
def test_param_allowlist_refuses_overrides_and_unknown_keys(
    method: str, params: dict[str, object] | None
) -> None:
    assert not mp.check_outgoing(method, params).allowed


@pytest.mark.parametrize(
    "method,params",
    [
        (
            "thread/start",
            {
                **FB,
                "cwd": "/work/project",
                "model": "gpt-x",
                "sandbox": "workspace-write",
                "approvalPolicy": "on-request",
                "approvalsReviewer": "user",
                "developerInstructions": "d",
                "baseInstructions": "b",
                "ephemeral": False,
            },
        ),
        ("thread/start", {**FB, "sandbox": "read-only", "approvalPolicy": "untrusted"}),
        (
            "thread/resume",
            {
                "threadId": "t",
                "cwd": "/w",
                "model": "m",
                "sandbox": "read-only",
                "approvalPolicy": "untrusted",
                "approvalsReviewer": "user",
                "excludeTurns": False,
            },
        ),
        ("thread/read", {"threadId": "t", "includeTurns": True}),
        ("turn/start", {"threadId": "t", "input": [{"type": "text", "text": "hi"}]}),
        (
            "turn/start",
            {
                "threadId": "t",
                "input": [
                    {"type": "text", "text": "a", "text_elements": []},
                    {"type": "text", "text": "b"},
                ],
            },
        ),
        ("account/read", {"refreshToken": False}),
        ("config/read", {"includeLayers": True, "cwd": "/w"}),
        ("initialize", {**INIT, "capabilities": {"experimentalApi": False}}),
        ("initialize", {"clientInfo": {"name": "h", "title": "H", "version": "1"}}),
    ],
)
def test_param_allowlist_accepts_adapter_shapes(method: str, params: dict[str, object]) -> None:
    decision = mp.check_outgoing(method, params)
    assert decision.allowed, decision.reason


def test_every_allowed_request_has_a_param_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    assert set(mp.ALLOWED_CLIENT_REQUESTS) == set(mp.ALLOWED_PARAM_KEYS)
    monkeypatch.setattr(mp, "ALLOWED_CLIENT_REQUESTS", mp.ALLOWED_CLIENT_REQUESTS | {"thread/fork"})
    assert not mp.check_outgoing("thread/fork", {}).allowed


def test_explicitly_denied_keys_are_never_allowed_keys() -> None:
    for keys in mp.ALLOWED_PARAM_KEYS.values():
        assert not (keys & mp.EXPLICITLY_DENIED_PARAM_KEYS)


# The vendored generated bundle is the default; AGENT_HARNESS_CODEX_SCHEMA_DIR overrides it.
_SCHEMA_DIR = os.environ.get("AGENT_HARNESS_CODEX_SCHEMA_DIR") or str(
    Path(__file__).resolve().parents[1] / "fixtures" / "codex_schema"
)
_SCHEMA_FILES = {
    "initialize": "v1/InitializeParams.json",
    "thread/start": "v2/ThreadStartParams.json",
    "thread/resume": "v2/ThreadResumeParams.json",
    "thread/read": "v2/ThreadReadParams.json",
    "turn/start": "v2/TurnStartParams.json",
    "turn/interrupt": "v2/TurnInterruptParams.json",
    "account/read": "v2/GetAccountParams.json",
    "config/read": "v2/ConfigReadParams.json",
}


def test_every_allowed_key_exists_in_the_schema_bundle() -> None:
    assert _SCHEMA_DIR is not None
    base = Path(_SCHEMA_DIR)
    for method, keys in mp.ALLOWED_PARAM_KEYS.items():
        if method == "account/rateLimits/read":
            document = json.loads((base / "v2/NullableGetAccountRateLimitsParams.json").read_text())
            properties = document["definitions"]["GetAccountRateLimitsParams"]["properties"]
        else:
            properties = json.loads((base / _SCHEMA_FILES[method]).read_text())["properties"]
        assert keys <= set(properties), (method, keys - set(properties))
    capabilities = json.loads((base / "v1/InitializeParams.json").read_text())["definitions"][
        "InitializeCapabilities"
    ]["properties"]
    assert "experimentalApi" in capabilities


def test_server_request_name_sets() -> None:
    assert mp.SERVER_APPROVAL_REQUEST_METHODS == {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "applyPatchApproval",
        "execCommandApproval",
    }
    assert mp.SERVER_APPROVAL_REQUEST_METHODS < mp.KNOWN_SERVER_REQUEST_METHODS
    assert len(mp.KNOWN_SERVER_REQUEST_METHODS) == 11
    assert not (mp.KNOWN_SERVER_REQUEST_METHODS & mp.ALLOWED_CLIENT_REQUESTS)


def _mediated_thread_start() -> dict[str, object]:
    return {
        **FB,
        "cwd": "/workspace",
        "sandbox": "read-only",
        "approvalPolicy": "on-request",
        "approvalsReviewer": "user",
        "developerInstructions": "fixed harness instructions",
        "dynamicTools": developer_tool_definitions(),
    }


def test_stable_policy_still_refuses_experimental_capability_and_dynamic_tools() -> None:
    assert not mp.check_outgoing(
        "initialize", {**INIT, "capabilities": {"experimentalApi": True}}
    ).allowed
    assert not mp.check_outgoing(
        "thread/start", {**FB, "dynamicTools": developer_tool_definitions()}
    ).allowed


def test_mediated_policy_allows_only_fixed_experimental_initialization() -> None:
    params = {**INIT, "capabilities": {"experimentalApi": True}}
    decision = mp.check_outgoing_developer_mediated("initialize", params)
    assert decision.allowed, decision.reason
    assert params["capabilities"] == {"experimentalApi": True}

    assert not mp.check_outgoing_developer_mediated("initialize", INIT).allowed
    assert not mp.check_outgoing_developer_mediated(
        "initialize", {**params, "capabilities": {"experimentalApi": True, "extensions": {}}}
    ).allowed
    assert not mp.check_outgoing_developer_mediated(
        "initialize", {**params, "capabilities": {"experimentalApi": 1}}
    ).allowed
    assert not mp.check_outgoing_developer_mediated("initialize", {**params, "extra": 1}).allowed


def test_mediated_policy_allows_only_fixed_read_only_thread_registration() -> None:
    params = _mediated_thread_start()
    decision = mp.check_outgoing_developer_mediated("thread/start", params)
    assert decision.allowed, decision.reason
    assert params["dynamicTools"] == developer_tool_definitions()

    reordered = _mediated_thread_start()
    tools = cast(list[dict[str, object]], reordered["dynamicTools"])
    reordered["dynamicTools"] = [dict(reversed(tuple(item.items()))) for item in tools]
    assert mp.check_outgoing_developer_mediated("thread/start", reordered).allowed

    for mutation in (
        "tool_name",
        "tool_schema",
        "extra_tool",
        "sandbox",
        "approval",
        "reviewer",
        "config",
        "service_tier",
        "unknown",
    ):
        changed = _mediated_thread_start()
        if mutation in {"tool_name", "tool_schema", "extra_tool"}:
            tools = cast(list[dict[str, object]], changed["dynamicTools"])
            if mutation == "tool_name":
                tools[0]["name"] = "exec_command"
            elif mutation == "tool_schema":
                schema = cast(dict[str, object], tools[0]["inputSchema"])
                schema["additionalProperties"] = True
            else:
                tools.append({"type": "function", "name": "extra"})
        elif mutation == "sandbox":
            changed["sandbox"] = "workspace-write"
        elif mutation == "approval":
            changed["approvalPolicy"] = "untrusted"
        elif mutation == "reviewer":
            changed["approvalsReviewer"] = "auto_review"
        elif mutation == "config":
            changed["config"] = {}
        elif mutation == "service_tier":
            changed["serviceTier"] = "priority"
        else:
            changed["unknown"] = True
        assert not mp.check_outgoing_developer_mediated("thread/start", changed).allowed


def test_mediated_policy_requires_the_session_tool_set() -> None:
    for read_only in (False, True):
        params = _mediated_thread_start()
        params["dynamicTools"] = developer_tool_definitions(read_only=not read_only)
        decision = mp.check_outgoing_developer_mediated("thread/start", params, read_only=read_only)
        assert not decision.allowed
        assert decision.reason == "dynamicTools differ from the fixed Developer protocol"


def test_mediated_policy_keeps_resume_and_existing_denials_closed() -> None:
    assert not mp.check_outgoing_developer_mediated("thread/resume", {"threadId": "t"}).allowed
    assert not mp.check_outgoing_developer_mediated(
        "account/rateLimitResetCredit/consume", {}
    ).allowed
    assert mp.check_outgoing_developer_mediated(
        "turn/start", {"threadId": "t", "input": [{"type": "text", "text": "x"}]}
    ).allowed
