"""Behavior of the Codex app-server stdio client against a scriptable fake child process."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from agent_harness.providers.codex.client import (
    SERVER_REQUEST_METHODS,
    AppServerClient,
    AppServerStateError,
    CallTimeoutError,
    ClientClosedError,
    ClientLimits,
    ClientState,
    HandshakeError,
    LaunchError,
    LaunchSpec,
    NotificationOverflowError,
    OutgoingDecision,
    OutgoingVerdict,
    PolicyDeniedError,
    ProcessExitedError,
    ProtocolViolationError,
    ResourceLimitError,
    ServerRequestHandler,
)
from agent_harness.providers.codex.jsonrpc import (
    JsonRpcError,
    JsonRpcNotification,
    JsonRpcProtocolError,
    JsonRpcRequest,
)

FAKE_SERVER = Path(__file__).resolve().parents[1] / "codex_fake_app_server.py"

FAST = ClientLimits(
    default_call_timeout=5.0,
    handshake_timeout=5.0,
    server_request_timeout=2.0,
    close_grace=0.3,
    term_wait=0.5,
    kill_wait=3.0,
    exit_drain=0.1,
)


def alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat[stat.rfind(")") + 2] != "Z"


async def assert_gone(*pids: int) -> None:
    deadline = time.monotonic() + 3.0
    while any(alive(pid) for pid in pids) and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert not [pid for pid in pids if alive(pid)]


class Policy:
    """Test double for OutgoingCheck."""

    def __init__(self, deny: frozenset[str] = frozenset()) -> None:
        self.deny = deny
        self.seen: list[str] = []

    def __call__(self, method: str, params: Any) -> OutgoingDecision:
        self.seen.append(method)
        return OutgoingVerdict(method not in self.deny, "denied by test policy")


class Handler:
    """Server request handler double that records requests."""

    def __init__(self, result: Any = None, error: Exception | None = None, delay: float = 0.0):
        self.result = result
        self.error = error
        self.delay = delay
        self.seen: list[JsonRpcRequest] = []

    async def __call__(self, request: JsonRpcRequest) -> Any:
        self.seen.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return self.result


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.log = tmp_path / "received.log"
        self.policy = Policy()
        self.clients: list[AppServerClient] = []

    def spec(self, *flags: str, env: dict[str, str] | None = None) -> LaunchSpec:
        return LaunchSpec(
            argv=(sys.executable, "-I", str(FAKE_SERVER), "--log", str(self.log), *flags),
            env=env or {},
            cwd=str(self.tmp_path),
        )

    def build(
        self,
        *flags: str,
        policy: Any = None,
        handler: ServerRequestHandler | None = None,
        limits: ClientLimits = FAST,
        env: dict[str, str] | None = None,
    ) -> AppServerClient:
        client = AppServerClient(
            self.spec(*flags, env=env),
            check_outgoing=policy if policy is not None else self.policy,
            server_request_handler=handler,
            limits=limits,
            client_version="9.9.9",
        )
        self.clients.append(client)
        return client

    async def start(self, *flags: str, **kwargs: Any) -> AppServerClient:
        client = self.build(*flags, **kwargs)
        await client.start()
        return client

    def received(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(raw) for raw in self.log.read_text().splitlines()]


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    value = Rig(tmp_path)
    yield value
    for client in value.clients:
        await client.close()
        if client.pid is not None:
            await assert_gone(client.pid)


async def server_reply(client: AppServerClient) -> dict[str, Any]:
    async with asyncio.timeout(3.0):
        async for note in client.notifications:
            if note.method == "test/serverReply":
                assert isinstance(note.params, dict)
                return note.params
    raise AssertionError("stream ended without a server reply")


async def spawn_grandchild(
    client: AppServerClient, tmp_path: Path, *, ignore_term: bool, inherit_pipes: bool = False
) -> int:
    result = await client.call(
        "test/spawnGrandchild",
        {
            "readyFile": str(tmp_path / f"ready-{time.monotonic_ns()}"),
            "ignoreTerm": ignore_term,
            "inheritPipes": inherit_pipes,
        },
    )
    pid = int(result["grandchild"])
    assert alive(pid)
    return pid


# ---- launch spec --------------------


def test_launch_spec_validates_and_hides_environment() -> None:
    spec = LaunchSpec(argv=("/bin/true",), env={"TOKEN": "s3cr3t-value"}, cwd="/")
    assert "s3cr3t-value" not in repr(spec)
    with pytest.raises(TypeError):
        spec.env["X"] = "1"  # type: ignore[index]
    for bad in (
        {"argv": (), "env": {}, "cwd": "/"},
        {"argv": ("relative",), "env": {}, "cwd": "/"},
        {"argv": ("/bin/true", "a\0b"), "env": {}, "cwd": "/"},
        {"argv": ("/bin/true",), "env": {}, "cwd": "relative"},
        {"argv": ("/bin/true",), "env": {"A=B": "1"}, "cwd": "/"},
        {"argv": ("/bin/true",), "env": {"A": 1}, "cwd": "/"},
    ):
        with pytest.raises(ValueError):
            LaunchSpec(**bad)  # type: ignore[arg-type]


def test_limits_must_be_positive() -> None:
    with pytest.raises(ValueError):
        ClientLimits(max_buffered_notifications=0)


async def test_missing_executable_is_a_launch_error(tmp_path: Path) -> None:
    client = AppServerClient(
        LaunchSpec(argv=(str(tmp_path / "missing"),), env={}, cwd=str(tmp_path)),
        check_outgoing=Policy(),
    )
    with pytest.raises(LaunchError):
        await client.start()
    assert client.state is ClientState.CLOSED
    await client.close()


async def test_process_gets_exact_env_cwd_and_new_process_group(rig: Rig) -> None:
    client = await rig.start(env={"ONLY_THIS": "1"})
    info = await client.call("test/process")
    assert info["env"]["ONLY_THIS"] == "1"
    assert "PATH" not in info["env"] and "HOME" not in info["env"]
    assert info["cwd"] == str(rig.tmp_path)
    assert info["pgid"] == info["pid"] == client.pid
    assert info["pgid"] != os.getpgid(0)


# ---- handshake --------------------


async def test_handshake_order_and_payload(rig: Rig) -> None:
    client = await rig.start()
    assert client.state is ClientState.READY
    assert client.initialize_result is not None
    assert client.initialize_result["userAgent"] == "fake/0"
    assert await client.call("test/echo", {"a": 1}) == {"a": 1}
    first, second, third = rig.received()
    assert first["method"] == "initialize"
    assert first["params"] == {
        "clientInfo": {"name": "agent-harness", "version": "9.9.9"},
        "capabilities": {"experimentalApi": False},
    }
    assert "jsonrpc" not in first
    assert second == {"method": "initialized"}
    assert third["method"] == "test/echo"
    assert rig.policy.seen == ["test/echo"]  # handshake traffic bypasses the outgoing check


async def test_call_before_handshake_completes_is_refused_and_writes_nothing(rig: Rig) -> None:
    client = rig.build("--init-delay", "0.4")
    with pytest.raises(AppServerStateError):
        await client.call("test/echo")
    starter = asyncio.create_task(client.start())
    while client.pid is None:
        await asyncio.sleep(0.01)
    with pytest.raises(AppServerStateError):
        await client.call("test/echo")
    with pytest.raises(AppServerStateError):
        await client.notify("test/echo")
    await starter
    assert [m.get("method") for m in rig.received()] == ["initialize", "initialized"]
    with pytest.raises(AppServerStateError):
        await client.start()


async def test_handshake_error_response_terminates_child(rig: Rig) -> None:
    client = rig.build("--init-error")
    with pytest.raises(HandshakeError):
        await client.start()
    assert client.pid is not None
    await client.close()
    await assert_gone(client.pid)
    assert isinstance(client.failure, HandshakeError)


async def test_handshake_timeout_terminates_child(rig: Rig) -> None:
    client = rig.build("--no-init", limits=dataclasses.replace(FAST, handshake_timeout=0.2))
    with pytest.raises(HandshakeError):
        await client.start()
    assert client.pid is not None
    await assert_gone(client.pid)


async def test_start_cancellation_still_terminates_child(rig: Rig) -> None:
    client = rig.build("--no-init")
    starter = asyncio.create_task(client.start())
    while client.pid is None:
        await asyncio.sleep(0.01)
    pid = client.pid
    starter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starter
    assert not alive(pid)  # teardown finished before the cancellation propagated
    assert client.termination is not None


# ---- correlation, timeout, errors --------------------


async def test_concurrent_calls_are_correlated_out_of_order(rig: Rig) -> None:
    client = await rig.start()
    slow = asyncio.create_task(client.call("test/delay", {"ms": 300, "value": "slow"}))
    fast = asyncio.create_task(client.call("test/delay", {"ms": 0, "value": "fast"}))
    echo = asyncio.create_task(client.call("test/echo", {"v": 3}))
    assert await fast == "fast"
    assert await echo == {"v": 3}
    assert not slow.done()
    assert await slow == "slow"
    ids = [m["id"] for m in rig.received() if "id" in m]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert all(isinstance(i, int) for i in ids)


async def test_call_timeout_then_late_response_is_ignored(rig: Rig) -> None:
    client = await rig.start()
    with pytest.raises(CallTimeoutError) as info:
        await client.call("test/delay", {"ms": 300, "value": "late"}, timeout=0.1)
    assert info.value.method == "test/delay"
    await asyncio.sleep(0.4)  # the late response arrives and must not close the client
    assert client.failure is None
    assert await client.call("test/echo", {"ok": True}) == {"ok": True}


async def test_json_rpc_error_response_maps_to_typed_error(rig: Rig) -> None:
    client = await rig.start()
    with pytest.raises(JsonRpcError) as info:
        await client.call("test/error")
    assert (info.value.code, info.value.message) == (-32000, "boom")
    with pytest.raises(JsonRpcError) as unknown:
        await client.call("test/nope")
    assert unknown.value.code == -32601
    assert client.failure is None


async def test_pending_call_limit_fails_the_excess_call_only(rig: Rig) -> None:
    client = await rig.start(limits=dataclasses.replace(FAST, max_pending_calls=2))
    held = [asyncio.create_task(client.call("test/hang", timeout=30)) for _ in range(2)]
    await asyncio.sleep(0.05)
    with pytest.raises(ResourceLimitError):
        await client.call("test/echo")
    for task in held:
        task.cancel()
    await asyncio.gather(*held, return_exceptions=True)
    assert client.failure is None
    assert await client.call("test/echo", 1) == 1


async def test_oversize_outgoing_message_is_refused_without_writing(rig: Rig) -> None:
    client = await rig.start(limits=dataclasses.replace(FAST, max_line_bytes=4096))
    with pytest.raises(JsonRpcProtocolError):
        await client.call("test/echo", {"x": "a" * 10000})
    assert client.failure is None
    assert await client.call("test/echo", 1) == 1
    assert [m.get("method") for m in rig.received()] == ["initialize", "initialized", "test/echo"]


# ---- outgoing policy --------------------


async def test_policy_denial_raises_and_writes_nothing(rig: Rig) -> None:
    policy = Policy(deny=frozenset({"account/rateLimits/read"}))
    client = await rig.start(policy=policy)
    with pytest.raises(PolicyDeniedError) as info:
        await client.call("account/rateLimits/read", {"x": 1})
    assert info.value.method == "account/rateLimits/read"
    assert info.value.reason == "denied by test policy"
    with pytest.raises(PolicyDeniedError):
        await client.notify("account/rateLimits/read")
    assert await client.call("test/echo", 5) == 5  # ordering fence: earlier writes would be logged
    methods = [m.get("method") for m in rig.received()]
    assert "account/rateLimits/read" not in methods
    assert policy.seen == ["account/rateLimits/read", "account/rateLimits/read", "test/echo"]


async def test_policy_failures_deny_fail_closed(rig: Rig) -> None:
    class Raising:
        def __call__(self, method: str, params: Any) -> OutgoingDecision:
            raise RuntimeError("policy broke")

    class Truthy:
        def __call__(self, method: str, params: Any) -> Any:
            return type("D", (), {"allowed": "yes", "reason": ""})()

    class Async:
        async def __call__(self, method: str, params: Any) -> OutgoingDecision:
            await asyncio.sleep(0)
            return OutgoingVerdict(method == "test/echo", "async says no")

    for policy in (Raising(), Truthy()):
        client = await rig.start(policy=policy)
        with pytest.raises(PolicyDeniedError):
            await client.call("test/echo")
        await client.close()
    client = await rig.start(policy=Async())
    assert await client.call("test/echo", 2) == 2
    with pytest.raises(PolicyDeniedError, match="async says no"):
        await client.call("test/other")


# ---- notifications --------------------


async def test_notifications_are_streamed_in_order_then_stream_ends_on_close(rig: Rig) -> None:
    client = await rig.start()
    await client.call("test/notify", {"count": 3})
    seen: list[JsonRpcNotification] = []
    async with asyncio.timeout(3.0):
        async for note in client.notifications:
            seen.append(note)
            if len(seen) == 4:
                break
    assert [n.method for n in seen] == ["remoteControl/status/changed"] + ["test/tick"] * 3
    assert [n.params["n"] for n in seen[1:]] == [0, 1, 2]
    await client.close()
    assert [n async for n in client.notifications] == []
    with pytest.raises(ClientClosedError):
        await client.call("test/echo")


async def test_notification_overflow_fails_closed_after_buffered_items(rig: Rig) -> None:
    client = await rig.start(limits=dataclasses.replace(FAST, max_buffered_notifications=5))
    with pytest.raises(NotificationOverflowError):
        await client.call("test/notify", {"count": 50})
    delivered = 0
    with pytest.raises(NotificationOverflowError):
        async for _ in client.notifications:
            delivered += 1
    assert delivered == 5
    report = await client.close()
    assert report.group_gone
    assert isinstance(client.failure, NotificationOverflowError)


# ---- server requests --------------------


async def test_handler_result_is_sent_back_verbatim(rig: Rig) -> None:
    handler = Handler(result={"decision": "accept"})
    client = await rig.start(handler=handler)
    await client.call(
        "test/serverRequest",
        {"method": "item/commandExecution/requestApproval", "params": {"command": "ls"}, "id": 7},
    )
    reply = await server_reply(client)
    assert reply == {"id": 7, "result": {"decision": "accept"}}
    assert handler.seen == [
        JsonRpcRequest(7, "item/commandExecution/requestApproval", {"command": "ls"})
    ]


@pytest.mark.parametrize(
    ("method", "expected"),
    [
        ("item/commandExecution/requestApproval", {"result": {"decision": "decline"}}),
        ("item/fileChange/requestApproval", {"result": {"decision": "decline"}}),
        ("applyPatchApproval", {"result": {"decision": "denied"}}),
        ("execCommandApproval", {"result": {"decision": "denied"}}),
        ("item/permissions/requestApproval", {"result": {"permissions": {}}}),
        ("mcpServer/elicitation/request", {"result": {"action": "decline"}}),
        (
            "item/tool/requestUserInput",
            {"error": {"code": -32603, "message": "request not handled"}},
        ),
        ("item/tool/call", {"error": {"code": -32603, "message": "request not handled"}}),
        (
            "account/chatgptAuthTokens/refresh",
            {"error": {"code": -32603, "message": "request not handled"}},
        ),
    ],
)
async def test_server_request_without_handler_is_declined_never_accepted(
    rig: Rig, method: str, expected: dict[str, Any]
) -> None:
    assert method in SERVER_REQUEST_METHODS
    client = await rig.start()
    await client.call("test/serverRequest", {"method": method})
    reply = await server_reply(client)
    assert reply == {"id": "srv-1", **expected}


@pytest.mark.parametrize("mode", ["raises", "none", "timeout", "unserializable"])
async def test_failing_handler_falls_back_to_decline(rig: Rig, mode: str) -> None:
    handler = {
        "raises": Handler(error=RuntimeError("handler broke")),
        "none": Handler(result=None),
        "timeout": Handler(result={"decision": "accept"}, delay=5.0),
        "unserializable": Handler(result={"decision": object()}),
    }[mode]
    client = await rig.start(
        handler=handler, limits=dataclasses.replace(FAST, server_request_timeout=0.2)
    )
    await client.call("test/serverRequest", {"method": "item/fileChange/requestApproval"})
    reply = await server_reply(client)
    assert reply == {"id": "srv-1", "result": {"decision": "decline"}}
    assert len(handler.seen) == 1
    assert client.failure is None


async def test_unknown_server_request_method_gets_error_and_skips_handler(rig: Rig) -> None:
    handler = Handler(result={"decision": "accept"})
    client = await rig.start(handler=handler)
    await client.call("test/serverRequest", {"method": "item/unknown/requestApproval", "id": 9})
    reply = await server_reply(client)
    assert reply == {"id": 9, "error": {"code": -32601, "message": "method not found"}}
    assert handler.seen == []


async def test_slow_handler_does_not_block_calls_or_other_requests(rig: Rig) -> None:
    gate = asyncio.Event()

    async def handler(request: JsonRpcRequest) -> Any:
        await gate.wait()
        return {"decision": "accept"}

    client = await rig.start(handler=handler)
    await client.call("test/serverRequest", {"method": "item/fileChange/requestApproval"})
    assert await client.call("test/echo", "while-waiting") == "while-waiting"
    gate.set()
    assert await server_reply(client) == {"id": "srv-1", "result": {"decision": "accept"}}


async def test_server_request_flood_fails_closed(rig: Rig) -> None:
    gate = asyncio.Event()

    async def handler(request: JsonRpcRequest) -> Any:
        await gate.wait()
        return {"decision": "accept"}

    client = await rig.start(
        handler=handler, limits=dataclasses.replace(FAST, max_concurrent_server_requests=2)
    )
    for index in range(2):
        await client.call(
            "test/serverRequest", {"method": "item/fileChange/requestApproval", "id": index}
        )
    with pytest.raises(ResourceLimitError):  # the third request arrives before its response
        await client.call(
            "test/serverRequest", {"method": "item/fileChange/requestApproval", "id": 2}
        )
    assert isinstance(await asyncio.wait_for(client.wait_closed(), 3.0), ResourceLimitError)


# ---- protocol violations --------------------


@pytest.mark.parametrize(
    "bad_line",
    ["this is not json", "[1, 2]", '{"id": 999, "result": {}}', '{"id": 1.5, "result": 1}'],
)
async def test_protocol_violation_closes_client_and_kills_child(rig: Rig, bad_line: str) -> None:
    client = await rig.start()
    with pytest.raises(ProtocolViolationError):
        await client.call("test/raw", {"line": bad_line})
    assert isinstance(client.failure, ProtocolViolationError)
    assert client.state is ClientState.CLOSED
    with pytest.raises(ProtocolViolationError):
        await client.call("test/echo")
    report = await client.close()
    assert report.group_gone
    assert client.pid is not None
    await assert_gone(client.pid)


async def test_oversize_incoming_line_is_a_fatal_protocol_error(rig: Rig) -> None:
    client = await rig.start(limits=dataclasses.replace(FAST, max_line_bytes=4096))
    with pytest.raises(ProtocolViolationError, match="maximum size"):
        await client.call("test/oversize", {"bytes": 20000})
    report = await client.close()
    assert report.group_gone


# ---- process exit --------------------


async def test_child_exit_mid_call_fails_all_pending_with_exit_code_and_stderr(rig: Rig) -> None:
    client = await rig.start(env={"HARNESS_SECRET": "s3cr3t-env-value"})
    other = asyncio.create_task(client.call("test/hang", timeout=30))
    await asyncio.sleep(0.05)
    with pytest.raises(ProcessExitedError) as info:
        await client.call("test/exit", {"code": 3, "stderr": "fatal: boom-stderr-text"})
    assert info.value.exit_code == 3
    assert "boom-stderr-text" in info.value.stderr_tail
    assert "boom-stderr-text" not in str(info.value)
    assert "s3cr3t-env-value" not in info.value.stderr_tail + str(info.value)
    with pytest.raises(ProcessExitedError):
        await other
    assert client.failure is info.value or isinstance(client.failure, ProcessExitedError)
    with pytest.raises(ProcessExitedError):
        await client.call("test/echo")


async def test_response_written_just_before_exit_is_not_lost(rig: Rig) -> None:
    client = await rig.start()
    assert await client.call("test/respondThenExit") == {"last": True}
    assert isinstance(await asyncio.wait_for(client.wait_closed(), 3.0), ProcessExitedError)


async def test_stderr_tail_is_bounded(rig: Rig) -> None:
    client = await rig.start(limits=dataclasses.replace(FAST, stderr_ring_bytes=1024))
    await client.call("test/stderr", {"bytes": 20000})
    deadline = time.monotonic() + 3.0
    while len(client.stderr_tail()) < 1024 and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    assert len(client.stderr_tail()) == 1024


# ---- close and containment --------------------


async def test_graceful_close_does_not_escalate(rig: Rig) -> None:
    client = await rig.start()
    report = await client.close()
    assert (report.exit_code, report.escalated_term, report.escalated_kill) == (0, False, False)
    assert report.group_gone
    assert await client.close() == report  # idempotent
    assert client.failure is not None and isinstance(client.failure, ClientClosedError)


async def test_close_with_hung_child_and_sigterm_ignoring_grandchild_leaves_nothing(
    rig: Rig,
) -> None:
    client = await rig.start()
    await client.call("test/ignoreSigterm")
    await client.call("test/ignoreStdinClose")
    grandchild = await spawn_grandchild(client, rig.tmp_path, ignore_term=True, inherit_pipes=True)
    assert client.pid is not None
    leader = client.pid
    hung = asyncio.create_task(client.call("test/hang", timeout=30))
    await asyncio.sleep(0.05)
    report = await client.close()
    assert report.escalated_term and report.escalated_kill
    assert report.group_gone
    assert not alive(leader) and not alive(grandchild)
    with pytest.raises(ClientClosedError):
        await hung


async def test_grandchild_surviving_a_child_exit_is_killed_with_the_group(rig: Rig) -> None:
    client = await rig.start()
    grandchild = await spawn_grandchild(client, rig.tmp_path, ignore_term=True)
    with pytest.raises(ProcessExitedError):
        await client.call("test/exit", {"code": 0})
    report = await client.close()
    assert report.group_gone and report.escalated_kill
    assert not alive(grandchild)


async def test_grandchild_holding_stdout_open_still_fails_pending_calls(rig: Rig) -> None:
    client = await rig.start()
    grandchild = await spawn_grandchild(client, rig.tmp_path, ignore_term=False, inherit_pipes=True)
    with pytest.raises(ProcessExitedError) as info:
        await client.call("test/exit", {"code": 5})
    assert info.value.exit_code == 5
    await client.close()
    assert not alive(grandchild)


# ---- caller cancellation --------------------


async def test_cancelled_call_is_abandoned_and_client_stays_usable(rig: Rig) -> None:
    client = await rig.start()
    task = asyncio.create_task(client.call("test/delay", {"ms": 200, "value": "late"}))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)  # late response must be ignored, not treated as unknown id
    assert client.failure is None
    assert await client.call("test/echo", 1) == 1


async def test_cancelling_close_still_completes_teardown(rig: Rig) -> None:
    client = await rig.start()
    await client.call("test/ignoreSigterm")
    await client.call("test/ignoreStdinClose")
    grandchild = await spawn_grandchild(client, rig.tmp_path, ignore_term=True)
    leader = client.pid
    assert leader is not None
    closer = asyncio.create_task(client.close())
    await asyncio.sleep(0.1)  # inside the stdin-close grace period
    closer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await closer
    assert not alive(leader) and not alive(grandchild)  # no waiting: cleanup finished first
    assert client.termination is not None and client.termination.group_gone


async def test_cancellation_inside_context_manager_terminates_the_tree(rig: Rig) -> None:
    pids: list[int] = []

    async def body() -> None:
        client = rig.build()
        async with client:
            assert client.pid is not None
            pids.append(client.pid)
            pids.append(await spawn_grandchild(client, rig.tmp_path, ignore_term=True))
            await client.call("test/hang", timeout=30)

    task = asyncio.create_task(body())
    while len(pids) < 2:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not any(alive(pid) for pid in pids)
