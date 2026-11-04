"""Newline-delimited JSON-RPC message model and framing for `codex app-server`.

The app-server wire format is JSON-RPC without the `jsonrpc` version member. Incoming messages
may carry `"jsonrpc": "2.0"`; outgoing messages never do. This module is pure: it parses and
builds single-line messages and owns no I/O.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

DEFAULT_MAX_LINE_BYTES = 8 * 1024 * 1024

JsonRpcId = int | str


class JsonRpcProtocolError(ValueError):
    """A message violates the framing or the JSON-RPC message shape."""


class JsonRpcError(Exception):
    """A JSON-RPC error response received from the server."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"JSON-RPC error {code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class JsonRpcRequest:
    """A request that expects a response (server-to-client in practice)."""

    id: JsonRpcId
    method: str
    params: Any = None


@dataclass(frozen=True)
class JsonRpcNotification:
    method: str
    params: Any = None


@dataclass(frozen=True)
class JsonRpcResponse:
    id: JsonRpcId
    result: Any


@dataclass(frozen=True)
class JsonRpcErrorResponse:
    id: JsonRpcId
    code: int
    message: str


JsonRpcMessage = JsonRpcRequest | JsonRpcNotification | JsonRpcResponse | JsonRpcErrorResponse


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON number {name}")


def _valid_id(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int | str)


def decode_line(line: bytes) -> JsonRpcMessage:
    """Parse one newline-terminated frame; raise JsonRpcProtocolError on any defect.

    Error text never echoes frame content.
    """
    try:
        payload = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise JsonRpcProtocolError("frame is not valid UTF-8 JSON") from None
    if not isinstance(payload, dict):
        raise JsonRpcProtocolError("frame is not a JSON object")
    version = payload.get("jsonrpc")
    if version is not None and version != "2.0":
        raise JsonRpcProtocolError("unsupported jsonrpc version")
    params = payload.get("params")
    if params is not None and not isinstance(params, dict | list):
        raise JsonRpcProtocolError("params must be an object or array")

    if "method" in payload:
        method = payload["method"]
        if not isinstance(method, str) or not method:
            raise JsonRpcProtocolError("method must be a non-empty string")
        if "id" not in payload:
            return JsonRpcNotification(method=method, params=params)
        if not _valid_id(payload["id"]):
            raise JsonRpcProtocolError("invalid request id")
        return JsonRpcRequest(id=payload["id"], method=method, params=params)

    if "id" not in payload or not _valid_id(payload["id"]):
        raise JsonRpcProtocolError("response without a valid id")
    has_result = "result" in payload
    has_error = "error" in payload
    if has_result == has_error:
        raise JsonRpcProtocolError("response must carry exactly one of result and error")
    if has_result:
        return JsonRpcResponse(id=payload["id"], result=payload["result"])
    error = payload["error"]
    if not isinstance(error, dict):
        raise JsonRpcProtocolError("error member must be an object")
    code = error.get("code")
    message = error.get("message")
    if isinstance(code, bool) or not isinstance(code, int) or not isinstance(message, str):
        raise JsonRpcProtocolError("error member needs an integer code and a string message")
    return JsonRpcErrorResponse(id=payload["id"], code=code, message=message)


def _dump(obj: dict[str, Any], max_line_bytes: int) -> bytes:
    try:
        text = json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise JsonRpcProtocolError("message is not JSON serializable") from None
    data = text.encode("ascii") + b"\n"
    if len(data) > max_line_bytes:
        raise JsonRpcProtocolError("message exceeds the maximum line size")
    return data


def dump_params(params: Any, *, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES) -> str | None:
    """Serialize params once (None stays None) so what is checked is what is written."""
    if params is None:
        return None
    try:
        text = json.dumps(params, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise JsonRpcProtocolError("message is not JSON serializable") from None
    if len(text) >= max_line_bytes:
        raise JsonRpcProtocolError("message exceeds the maximum line size")
    return text


def _frame(head: str, params_text: str | None, max_line_bytes: int) -> bytes:
    text = head if params_text is None else f'{head},"params":{params_text}'
    data = ("{" + text + "}").encode("ascii") + b"\n"
    if len(data) > max_line_bytes:
        raise JsonRpcProtocolError("message exceeds the maximum line size")
    return data


def encode_request_text(
    request_id: JsonRpcId,
    method: str,
    params_text: str | None,
    *,
    max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
) -> bytes:
    """Build a request frame from params already serialized by dump_params."""
    try:
        head = f'"id":{json.dumps(request_id)},"method":{json.dumps(method)}'
    except (TypeError, ValueError):
        raise JsonRpcProtocolError("message is not JSON serializable") from None
    return _frame(head, params_text, max_line_bytes)


def encode_notification_text(
    method: str, params_text: str | None, *, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES
) -> bytes:
    try:
        head = f'"method":{json.dumps(method)}'
    except (TypeError, ValueError):
        raise JsonRpcProtocolError("message is not JSON serializable") from None
    return _frame(head, params_text, max_line_bytes)


def encode_request(
    request_id: JsonRpcId,
    method: str,
    params: Any = None,
    *,
    max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
) -> bytes:
    return encode_request_text(
        request_id,
        method,
        dump_params(params, max_line_bytes=max_line_bytes),
        max_line_bytes=max_line_bytes,
    )


def encode_notification(
    method: str, params: Any = None, *, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES
) -> bytes:
    return encode_notification_text(
        method, dump_params(params, max_line_bytes=max_line_bytes), max_line_bytes=max_line_bytes
    )


def encode_result(
    request_id: JsonRpcId, result: Any, *, max_line_bytes: int = DEFAULT_MAX_LINE_BYTES
) -> bytes:
    return _dump({"id": request_id, "result": result}, max_line_bytes)


def encode_error(
    request_id: JsonRpcId,
    code: int,
    message: str,
    *,
    max_line_bytes: int = DEFAULT_MAX_LINE_BYTES,
) -> bytes:
    return _dump({"id": request_id, "error": {"code": code, "message": message}}, max_line_bytes)
