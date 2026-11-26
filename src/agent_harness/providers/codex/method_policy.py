"""Outgoing JSON-RPC method policy for the Codex app-server.

Pure: decides whether the Harness may send a client request or notification. The
explicit denylist and denied prefixes are checked first and stay refused even if
the allowlist is later extended. Server-to-client requests are handled elsewhere;
only their known method names are listed here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agent_harness.providers.codex.developer_tools_protocol import (
    is_canonical_developer_tool_definitions,
)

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

# Server -> client request methods in the vendored generated schema.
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


@dataclass(frozen=True)
class MethodDecision:
    """Outcome of an outgoing-message check."""

    allowed: bool
    reason: str


def _deny(reason: str) -> MethodDecision:
    return MethodDecision(False, reason)


_Check = Callable[[object], bool]


def _is_str(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _is_abs_str(value: object) -> bool:
    return isinstance(value, str) and value.startswith("/") and "\x00" not in value


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_bool(value: object) -> bool:
    return isinstance(value, bool)


def _is_false(value: object) -> bool:
    return value is False


def _is_true(value: object) -> bool:
    return value is True


def _one_of(*allowed: str) -> _Check:
    return lambda value: isinstance(value, str) and value in allowed


def _is_client_info(value: object) -> bool:
    if not isinstance(value, Mapping) or not set(value) <= {"name", "title", "version"}:
        return False
    return (
        _is_str(value.get("name"))
        and _is_str(value.get("version"))
        and ("title" not in value or isinstance(value["title"], str))
    )


def _is_capabilities(value: object) -> bool:
    return (
        isinstance(value, Mapping)
        and set(value) <= {"experimentalApi"}
        and value.get("experimentalApi", False) is False
    )


def _is_text_input(value: object) -> bool:
    """A non-empty list of exactly {type: "text", text: non-empty str} items.

    text_elements is accepted only as an empty list. Every other UserInput variant
    (skill, mention, localImage, localAudio, image, audio) is refused: they can read
    arbitrary local paths or reach connectors.
    """
    if not isinstance(value, list) or not value:
        return False
    for item in value:
        if not isinstance(item, Mapping) or not set(item) <= {"type", "text", "text_elements"}:
            return False
        if item.get("type") != "text" or not _is_str(item.get("text")):
            return False
        if "text_elements" in item and item["text_elements"] != []:
            return False
    return True


@dataclass(frozen=True)
class _ParamSpec:
    checks: Mapping[str, _Check]
    required: frozenset[str] = frozenset()


_SANDBOX = _one_of("workspace-write", "read-only")
_APPROVAL = _one_of("on-request", "untrusted")
_REVIEWER = _one_of("user")

# Per-method parameter allowlist. Any key not listed is refused (a null value counts as
# present and must satisfy the key's check). Thread-level settings are the only source
# of sandbox, approval, model and cwd; turn/start carries none of them. Every key name
# exists in the vendored generated schema.
_PARAM_SPECS: Mapping[str, _ParamSpec] = MappingProxyType(
    {
        "initialize": _ParamSpec(
            {"clientInfo": _is_client_info, "capabilities": _is_capabilities},
            frozenset({"clientInfo"}),
        ),
        "thread/start": _ParamSpec(
            {
                "allowProviderModelFallback": _is_false,
                "cwd": _is_abs_str,
                "model": _is_str,
                "sandbox": _SANDBOX,
                "approvalPolicy": _APPROVAL,
                "approvalsReviewer": _REVIEWER,
                "developerInstructions": _is_text,
                "baseInstructions": _is_text,
                "ephemeral": _is_bool,
            },
            frozenset({"allowProviderModelFallback"}),
        ),
        "thread/resume": _ParamSpec(
            {
                "threadId": _is_str,
                "cwd": _is_abs_str,
                "model": _is_str,
                "sandbox": _SANDBOX,
                "approvalPolicy": _APPROVAL,
                "approvalsReviewer": _REVIEWER,
                "excludeTurns": _is_bool,
            },
            frozenset({"threadId"}),
        ),
        "thread/read": _ParamSpec(
            {"threadId": _is_str, "includeTurns": _is_bool}, frozenset({"threadId"})
        ),
        "turn/start": _ParamSpec(
            {"threadId": _is_str, "input": _is_text_input}, frozenset({"threadId", "input"})
        ),
        "turn/interrupt": _ParamSpec(
            {"threadId": _is_str, "turnId": _is_str}, frozenset({"threadId", "turnId"})
        ),
        "account/read": _ParamSpec({"refreshToken": _is_false}),
        "account/rateLimits/read": _ParamSpec(
            {"supportsLunaReserve": _is_false, "excludeResetCreditDetails": _is_true},
            frozenset({"supportsLunaReserve", "excludeResetCreditDetails"}),
        ),
        "config/read": _ParamSpec({"includeLayers": _is_bool, "cwd": _is_abs_str}),
    }
)

# Keys refused on purpose; listed for clearer reasons (an unknown key is refused anyway).
# config/permissions/modelProvider/serviceTier/profile override the generated profile,
# path/history load session content from arbitrary places, and the rest override
# thread-level sandbox, approval, model or cost settings on a turn.
EXPLICITLY_DENIED_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "config",
        "permissions",
        "modelProvider",
        "serviceTier",
        "serviceTierForTurn",
        "profile",
        "path",
        "history",
        "sandboxPolicy",
        "collaborationMode",
        "cyberAccessProgram",
        "effort",
        "multiAgentMode",
        "runtimeWorkspaceRoots",
        "dynamicTools",
        "environments",
    }
)

ALLOWED_PARAM_KEYS: Mapping[str, frozenset[str]] = MappingProxyType(
    {method: frozenset(spec.checks) for method, spec in _PARAM_SPECS.items()}
)


def _guard_params(method: str, params: Mapping[str, object] | None) -> MethodDecision | None:
    spec = _PARAM_SPECS.get(method)
    if spec is None:
        return _deny(f"{method} has no parameter policy")
    values: Mapping[str, object] = params if params is not None else {}
    for key in values:
        if key in EXPLICITLY_DENIED_PARAM_KEYS:
            return _deny(f"parameter {key!r} is explicitly denied")
        if key not in spec.checks:
            return _deny(f"parameter {key!r} is not allowed for {method}")
    for key in spec.required:
        if key not in values:
            return _deny(f"parameter {key!r} is required for {method}")
    for key, value in values.items():
        if not spec.checks[key](value):
            return _deny(f"parameter {key!r} has a refused value")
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


def check_outgoing_developer_mediated(
    method: object, params: Mapping[str, object] | None = None, *, read_only: bool = False
) -> MethodDecision:
    """Allow fixed experimental initialization and tool registration for mediated sessions.

    All remaining parameters flow through the stable policy after the one reviewed field is
    removed or replaced. Native-only methods, including thread/resume, stay unavailable.
    """
    if method == "thread/resume":
        return _deny("thread/resume is not enabled for Developer")
    if method == "initialize":
        if not isinstance(params, Mapping):
            return _deny("mediated initialize requires an object")
        capabilities = params.get("capabilities")
        if (
            not isinstance(capabilities, Mapping)
            or set(capabilities) != {"experimentalApi"}
            or capabilities.get("experimentalApi") is not True
        ):
            return _deny("mediated initialize requires exactly experimentalApi=true")
        checked = dict(params)
        checked["capabilities"] = {"experimentalApi": False}
        return check_outgoing(method, checked)
    if method == "thread/start":
        if not isinstance(params, Mapping):
            return _deny("mediated thread/start requires an object")
        if not is_canonical_developer_tool_definitions(
            params.get("dynamicTools"), read_only=read_only
        ):
            return _deny("dynamicTools differ from the fixed Developer protocol")
        if (
            params.get("sandbox") != "read-only"
            or params.get("approvalPolicy") != "on-request"
            or params.get("approvalsReviewer") != "user"
        ):
            return _deny("mediated thread/start requires read-only sandbox and user approvals")
        checked = dict(params)
        checked.pop("dynamicTools", None)
        return check_outgoing(method, checked)
    return check_outgoing(method, params)
