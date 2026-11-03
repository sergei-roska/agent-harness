"""Outgoing JSON-RPC method policy for the Codex app-server.

Pure: decides whether the Harness may send a client request or notification. The
explicit denylist and denied prefixes are checked first and stay refused even if
the allowlist is later extended. Server-to-client requests are handled elsewhere;
only their known method names are listed here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

ALLOWED_CLIENT_REQUESTS: frozenset[str] = frozenset(
    {
        "initialize",
        "thread/start",
        "thread/resume",
        "thread/read",
        "turn/start",
        "turn/interrupt",
        "account/read",
        "account/rateLimits/read",
        "config/read",
    }
)

# Client notifications the Harness may send (not requests).
ALLOWED_CLIENT_NOTIFICATIONS: frozenset[str] = frozenset({"initialized"})

DENIED_CLIENT_METHODS: frozenset[str] = frozenset(
    {
        "account/rateLimitResetCredit/consume",
        "account/login/start",
        "account/login/cancel",
        "accountSession/switch",
        "review/start",
    }
)

DENIED_METHOD_PREFIXES: tuple[str, ...] = (
    "plugin/",
    "mcpServer/",
    "skills/",
    "hooks/",
    "fs/",
    "command/",
    "process/",
    "config/",
)

# Exact methods that are exempt from the prefix denylist (never from the exact one).
_PREFIX_EXEMPTIONS: frozenset[str] = frozenset({"config/read"})

# Server -> client request methods in the 0.166.0 generated schema.
SERVER_APPROVAL_REQUEST_METHODS: frozenset[str] = frozenset(
    {
        "item/commandExecution/requestApproval",
        "item/fileChange/requestApproval",
        "item/permissions/requestApproval",
        "applyPatchApproval",
        "execCommandApproval",
    }
)

KNOWN_SERVER_REQUEST_METHODS: frozenset[str] = SERVER_APPROVAL_REQUEST_METHODS | frozenset(
    {
        "account/chatgptAuthTokens/refresh",
        "attestation/generate",
        "currentTime/read",
        "item/tool/call",
        "item/tool/requestUserInput",
        "mcpServer/elicitation/request",
    }
)

_SANDBOX_GUARDED_METHODS = frozenset({"thread/start", "thread/resume", "turn/start"})


@dataclass(frozen=True)
class MethodDecision:
    """Outcome of an outgoing-message check."""

    allowed: bool
    reason: str


def _deny(reason: str) -> MethodDecision:
    return MethodDecision(False, reason)


def _guard_params(method: str, params: Mapping[str, object] | None) -> MethodDecision | None:
    values: Mapping[str, object] = params if params is not None else {}
    if method == "thread/start" and values.get("allowProviderModelFallback") is not False:
        return _deny("thread/start must send allowProviderModelFallback=false explicitly")
    if method == "thread/resume" and "allowProviderModelFallback" in values:
        if values["allowProviderModelFallback"] is not False:
            return _deny("allowProviderModelFallback must be false when sent")
    if method == "account/rateLimits/read":
        if values.get("supportsLunaReserve") is not False:
            return _deny("supportsLunaReserve must be sent as false")
        if values.get("excludeResetCreditDetails") is not True:
            return _deny("excludeResetCreditDetails must be sent as true")
    if method in _SANDBOX_GUARDED_METHODS:
        if values.get("sandbox") == "danger-full-access":
            return _deny("sandbox danger-full-access is not permitted")
        policy = values.get("sandboxPolicy")
        if isinstance(policy, Mapping) and policy.get("type") == "dangerFullAccess":
            return _deny("sandboxPolicy dangerFullAccess is not permitted")
        if values.get("approvalPolicy") == "never":
            return _deny("approvalPolicy never is not permitted")
        if "approvalsReviewer" in values and values["approvalsReviewer"] != "user":
            return _deny("approvalsReviewer must be user when sent")
    return None


def check_outgoing(method: object, params: Mapping[str, object] | None = None) -> MethodDecision:
    """Decide whether the Harness may send this method with these params."""
    if not isinstance(method, str) or not method:
        return _deny("method must be a non-empty string")
    if params is not None and not isinstance(params, Mapping):
        return _deny("params must be an object or absent")
    if method in DENIED_CLIENT_METHODS:
        return _deny("method is on the explicit denylist")
    if method not in _PREFIX_EXEMPTIONS and method.startswith(DENIED_METHOD_PREFIXES):
        return _deny("method prefix is denied")
    if method in ALLOWED_CLIENT_NOTIFICATIONS:
        return MethodDecision(True, "allowed client notification")
    if method not in ALLOWED_CLIENT_REQUESTS:
        return _deny("method is not on the allowlist")
    guard = _guard_params(method, params)
    if guard is not None:
        return guard
    return MethodDecision(True, "allowed client request")
