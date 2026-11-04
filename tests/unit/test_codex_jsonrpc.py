import json

import pytest

from agent_harness.providers.codex.jsonrpc import (
    JsonRpcError,
    JsonRpcErrorResponse,
    JsonRpcNotification,
    JsonRpcProtocolError,
    JsonRpcRequest,
    JsonRpcResponse,
    decode_line,
    encode_error,
    encode_notification,
    encode_request,
    encode_result,
)


def line(payload: object) -> bytes:
    return json.dumps(payload).encode("utf-8") + b"\n"


def test_decode_classifies_each_message_kind() -> None:
    assert decode_line(line({"id": 3, "method": "m", "params": {"a": 1}})) == JsonRpcRequest(
        3, "m", {"a": 1}
    )
    assert decode_line(line({"id": "s", "method": "m"})) == JsonRpcRequest("s", "m", None)
    assert decode_line(line({"method": "n", "params": [1]})) == JsonRpcNotification("n", [1])
    assert decode_line(line({"id": 1, "result": {"x": 1}})) == JsonRpcResponse(1, {"x": 1})
    assert decode_line(line({"id": 1, "result": None})) == JsonRpcResponse(1, None)
    assert decode_line(line({"id": 2, "error": {"code": -1, "message": "bad"}})) == (
        JsonRpcErrorResponse(2, -1, "bad")
    )


def test_decode_accepts_optional_version_member() -> None:
    assert decode_line(line({"jsonrpc": "2.0", "id": 1, "result": 1})) == JsonRpcResponse(1, 1)


@pytest.mark.parametrize(
    "raw",
    [
        b"not json\n",
        b"\xff\xfe\n",
        b"[1, 2]\n",
        b"3\n",
        b'{"id": 1, "result": NaN}\n',
        b'{"jsonrpc": "1.0", "id": 1, "result": 1}\n',
        b'{"id": 1}\n',
        b'{"id": 1, "result": 1, "error": {"code": 1, "message": "m"}}\n',
        b'{"id": true, "result": 1}\n',
        b'{"id": 1.5, "result": 1}\n',
        b'{"id": null, "result": 1}\n',
        b'{"result": 1}\n',
        b'{"method": "", "id": 1}\n',
        b'{"method": 5}\n',
        b'{"method": "m", "params": 5}\n',
        b'{"method": "m", "id": {}}\n',
        b'{"id": 1, "error": "x"}\n',
        b'{"id": 1, "error": {"code": "1", "message": "m"}}\n',
        b'{"id": 1, "error": {"code": 1}}\n',
        b"[" * 100000 + b"\n",
    ],
)
def test_decode_rejects_malformed_frames(raw: bytes) -> None:
    with pytest.raises(JsonRpcProtocolError):
        decode_line(raw)


def test_decode_error_text_does_not_echo_content() -> None:
    with pytest.raises(JsonRpcProtocolError) as info:
        decode_line(b"secret-token-value\n")
    assert "secret-token-value" not in str(info.value)


def test_encode_builds_single_ascii_lines_without_version_member() -> None:
    text = "line1\nline2 " + chr(233)
    data = encode_request(7, "thread/start", {"text": text})
    assert data.endswith(b"\n") and data.count(b"\n") == 1
    data.decode("ascii")
    assert json.loads(data) == {
        "id": 7,
        "method": "thread/start",
        "params": {"text": text},
    }
    assert json.loads(encode_request(1, "m")) == {"id": 1, "method": "m"}
    assert json.loads(encode_notification("initialized")) == {"method": "initialized"}
    assert json.loads(encode_result("a", {"decision": "decline"})) == {
        "id": "a",
        "result": {"decision": "decline"},
    }
    assert json.loads(encode_error(4, -32601, "nope")) == {
        "id": 4,
        "error": {"code": -32601, "message": "nope"},
    }


def test_encode_rejects_unserializable_non_finite_and_oversize() -> None:
    with pytest.raises(JsonRpcProtocolError):
        encode_request(1, "m", {"x": object()})
    with pytest.raises(JsonRpcProtocolError):
        encode_request(1, "m", {"x": float("nan")})
    with pytest.raises(JsonRpcProtocolError):
        encode_request(1, "m", {"x": "a" * 5000}, max_line_bytes=4096)


def test_json_rpc_error_carries_code_and_message() -> None:
    error = JsonRpcError(-32600, "bad request")
    assert (error.code, error.message) == (-32600, "bad request")
