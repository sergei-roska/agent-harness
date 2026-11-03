from __future__ import annotations

import pytest

from agent_harness.providers.codex import method_policy as mp

RATE_OK = {"supportsLunaReserve": False, "excludeResetCreditDetails": True}


@pytest.mark.parametrize(
    "method,params",
    [
        ("initialize", {"clientInfo": {"name": "h", "version": "1"}}),
        ("thread/start", {"allowProviderModelFallback": False}),
        ("thread/resume", {"threadId": "t"}),
        ("thread/resume", {"threadId": "t", "allowProviderModelFallback": False}),
        ("thread/read", {"threadId": "t"}),
        ("turn/start", {"threadId": "t", "input": []}),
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


@pytest.mark.parametrize("method", ["thread/start", "thread/resume"])
@pytest.mark.parametrize("value", [True, None, "false", 0, 1])
def test_fallback_flag_must_be_false_when_sent(method: str, value: object) -> None:
    assert not mp.check_outgoing(method, {"allowProviderModelFallback": value}).allowed
    assert mp.check_outgoing(method, {"allowProviderModelFallback": False}).allowed


@pytest.mark.parametrize("params", [None, {}, {"model": "m"}])
def test_thread_start_requires_explicit_fallback_false(params: dict[str, object] | None) -> None:
    assert not mp.check_outgoing("thread/start", params).allowed


def test_thread_resume_may_omit_fallback_flag() -> None:
    assert mp.check_outgoing("thread/resume", {"threadId": "t"}).allowed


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
    ],
)
def test_rate_limit_read_requires_both_guards(params: dict[str, object] | None) -> None:
    assert not mp.check_outgoing("account/rateLimits/read", params).allowed


@pytest.mark.parametrize(
    "method,params",
    [
        ("thread/start", {"sandbox": "danger-full-access"}),
        ("thread/resume", {"sandbox": "danger-full-access"}),
        ("turn/start", {"sandboxPolicy": {"type": "dangerFullAccess"}}),
        ("turn/start", {"approvalPolicy": "never"}),
        ("thread/start", {"approvalPolicy": "never"}),
        ("thread/start", {"approvalsReviewer": "auto_review"}),
        ("turn/start", {"approvalsReviewer": "guardian_subagent"}),
    ],
)
def test_dangerous_sandbox_and_approval_params_are_denied(
    method: str, params: dict[str, object]
) -> None:
    assert not mp.check_outgoing(method, params).allowed


def test_safe_sandbox_params_are_allowed() -> None:
    assert mp.check_outgoing(
        "thread/start",
        {
            "allowProviderModelFallback": False,
            "sandbox": "workspace-write",
            "approvalPolicy": "on-request",
            "approvalsReviewer": "user",
        },
    ).allowed
    assert mp.check_outgoing(
        "turn/start", {"sandboxPolicy": {"type": "workspaceWrite", "networkAccess": False}}
    ).allowed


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
