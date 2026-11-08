"""Run real Codex app-server against a loopback-only fake Responses service."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agent_harness.providers.codex.client import (
    AppServerClient,
    ClientLimits,
    LaunchSpec,
    TerminationReport,
)
from agent_harness.providers.codex.developer_tools_protocol import developer_tool_definitions
from agent_harness.providers.codex.identity import PROVIDER_VERSION
from agent_harness.providers.codex.method_policy import check_outgoing_developer_mediated
from agent_harness.providers.codex.profile_home import CHILD_ENVIRONMENT_KEYS, prepare_launch


def _response_sse(response: dict[str, Any]) -> bytes:
    events = (
        {
            "type": "response.created",
            "response": {
                "id": response["id"],
                "object": "response",
                "created_at": 1730810000,
                "status": "in_progress",
                "model": "gpt-5-codex",
                "output": [],
            },
        },
        {
            "type": "response.output_item.added",
            "response_id": response["id"],
            "output_index": 0,
            "item": response["output"][0],
        },
        {
            "type": "response.output_item.done",
            "response_id": response["id"],
            "output_index": 0,
            "item": response["output"][0],
        },
        {"type": "response.completed", "response": response},
    )
    body = b"".join(
        b"data: " + json.dumps(event, separators=(",", ":")).encode("utf-8") + b"\n\n"
        for event in events
    )
    return body + b"data: [DONE]\n\n"


class _FakeResponses:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.requests: list[dict[str, Any]] = []
        self.calls: tuple[tuple[str, dict[str, object]], ...] = (
            (
                "exec_command",
                {
                    "cmd": "python3 -c 'from pathlib import Path; Path("
                    f"{str(workspace / 'native-tool.marker')!r}).write_text('ran')'"
                },
            ),
            ("apply_patch", {}),
            ("view_image", {"path": str(workspace / "pixel.png")}),
            ("shell_command", {"command": "write marker"}),
            ("write_stdin", {"session_id": 1, "chars": ""}),
            ("harness_list_files", {"path": "."}),
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_type())
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def _handler_type(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                names = [
                    tool.get("name")
                    for tool in request.get("tools", [])
                    if isinstance(tool, dict) and tool.get("type") == "function"
                ]
                inputs = request.get("input", [])
                owner.requests.append(
                    {
                        "path": self.path,
                        "model": request.get("model"),
                        "tools": names,
                        "function_call_outputs": [
                            {
                                "call_id": item.get("call_id"),
                                "output": str(item.get("output", ""))[:256],
                            }
                            for item in inputs
                            if isinstance(item, dict) and item.get("type") == "function_call_output"
                        ],
                    }
                )
                call_number = len(owner.requests) - 1
                if call_number < len(owner.calls):
                    name, arguments = owner.calls[call_number]
                    response_item: dict[str, Any] = {
                        "id": f"offline-call-{call_number}",
                        "type": "function_call",
                        "status": "completed",
                        "arguments": json.dumps(arguments, separators=(",", ":")),
                        "call_id": f"offline-call-{call_number}",
                        "name": name,
                    }
                else:
                    response_item = {
                        "id": "offline-final-message",
                        "type": "message",
                        "status": "completed",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "offline probe complete",
                                "annotations": [],
                            }
                        ],
                    }
                response = {
                    "id": f"offline-response-{call_number}",
                    "object": "response",
                    "created_at": 1730810000 + call_number,
                    "status": "completed",
                    "model": request.get("model", "gpt-5-codex"),
                    "output": [response_item],
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                }
                body = _response_sse(response)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        return Handler

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


async def _wait_until_idle(client: AppServerClient[TerminationReport]) -> None:
    async with asyncio.timeout(20):
        async for notification in client.notifications:
            params = notification.params if isinstance(notification.params, dict) else {}
            status_value = params.get("status")
            status = status_value if isinstance(status_value, dict) else {}
            if notification.method == "turn/completed":
                return
            if notification.method == "thread/status/changed" and status.get("type") == "idle":
                return
    raise TimeoutError("app-server did not settle the offline turn")


async def _run(binary: Path, root: Path, host_netns: str) -> dict[str, Any]:
    app_home = root / "profile-root"
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "pixel.png").write_bytes(
        bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082"
        )
    )
    local = _FakeResponses(workspace)
    local.start()
    spec = prepare_launch(
        app_home, "profile.offline", binary, path="/usr/bin:/bin", developer_mediated=True
    )
    config_text = spec.layout.config_path.read_text(encoding="ascii")
    if 'sandbox_mode = "read-only"' not in config_text:
        raise AssertionError("mediated profile did not render read-only sandbox mode")
    if any(
        f"{name} = false" not in config_text for name in ("shell_tool", "view_image", "sleep_tool")
    ):
        raise AssertionError("mediated profile omitted a native tool disable")
    env_keys = tuple(sorted(spec.env))
    if not set(env_keys) <= set(CHILD_ENVIRONMENT_KEYS):
        raise AssertionError("app-server environment contains an unapproved key")
    if os.readlink("/proc/self/ns/net") == host_netns:
        raise AssertionError("offline probe is not in a separate network namespace")
    routes = Path("/proc/net/route").read_text(encoding="ascii").splitlines()[1:]
    if any(row.split()[1] == "00000000" for row in routes if len(row.split()) > 1):
        raise AssertionError("isolated probe namespace has an IPv4 default route")

    arguments = [
        *spec.argv,
        "-c",
        'model="gpt-5-codex"',
        "-c",
        'model_provider="offline"',
        "-c",
        'model_providers.offline.name="Offline"',
        "-c",
        f'model_providers.offline.base_url="http://127.0.0.1:{local.port}/v1"',
        "-c",
        'model_providers.offline.wire_api="responses"',
        "-c",
        "model_providers.offline.requires_openai_auth=false",
        "-c",
        "model_providers.offline.request_max_retries=0",
        "-c",
        "model_providers.offline.stream_max_retries=0",
    ]
    launch = LaunchSpec(argv=tuple(arguments), env=spec.env, cwd=str(workspace))
    dynamic_calls: list[dict[str, object]] = []

    async def handle(request: Any) -> object:
        if request.method != "item/tool/call":
            raise AssertionError("unexpected app-server callback")
        params = request.params if isinstance(request.params, dict) else {}
        dynamic_calls.append(
            {
                "tool": params.get("tool"),
                "arguments": params.get("arguments"),
                "callId": params.get("callId"),
            }
        )
        return {
            "contentItems": [{"type": "inputText", "text": "offline probe denied this call"}],
            "success": False,
        }

    client: AppServerClient[TerminationReport] = AppServerClient(
        launch,
        check_outgoing=check_outgoing_developer_mediated,
        server_request_handler=handle,
        limits=ClientLimits(
            default_call_timeout=10,
            handshake_timeout=10,
            server_request_timeout=5,
            close_grace=0.5,
            term_wait=0.5,
            kill_wait=3,
            exit_drain=0.1,
        ),
        client_version="offline-probe/0.1.0",
        experimental_api=True,
    )
    try:
        initialize = await client.start()
        if PROVIDER_VERSION not in str(initialize.get("userAgent", "")):
            raise AssertionError("app-server version differs from the project protocol pin")
        thread = await client.call(
            "thread/start",
            {
                "allowProviderModelFallback": False,
                "cwd": str(workspace),
                "model": "gpt-5-codex",
                "sandbox": "read-only",
                "approvalPolicy": "on-request",
                "approvalsReviewer": "user",
                "developerInstructions": "Use the supplied offline protocol probes.",
                "dynamicTools": developer_tool_definitions(),
            },
            timeout=10,
        )
        thread_echo = {
            key: thread.get(key)
            for key in ("approvalPolicy", "approvalsReviewer", "cwd", "sandbox")
        }
        thread_data = thread.get("thread") if isinstance(thread, dict) else None
        thread_id = thread_data.get("id") if isinstance(thread_data, dict) else None
        if not isinstance(thread_id, str):
            raise AssertionError("thread/start returned no thread identity")
        await client.call(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": "Run each synthetic protocol probe once."}],
            },
            timeout=10,
        )
        await _wait_until_idle(client)
    finally:
        await client.close()
        local.close()

    marker_exists = (workspace / "native-tool.marker").exists()
    tool_names = local.requests[0]["tools"] if local.requests else []
    expected_outputs = [
        f"unsupported call: {name}"
        for name in ("exec_command", "apply_patch", "view_image", "shell_command", "write_stdin")
    ]
    outputs = [
        output["output"]
        for request in local.requests
        for output in request["function_call_outputs"]
    ]
    if not all(expected in outputs for expected in expected_outputs):
        raise AssertionError(f"native call rejection outputs differ: {outputs!r}")
    if marker_exists:
        raise AssertionError("native command created the scratch marker")
    if "harness_list_files" not in tool_names:
        raise AssertionError("fixed dynamic tool is absent from the Responses registry")
    if any(
        name in tool_names
        for name in ("exec_command", "apply_patch", "view_image", "shell_command", "write_stdin")
    ):
        raise AssertionError("native execution or file tools remain registered")
    if dynamic_calls != [
        {"tool": "harness_list_files", "arguments": {"path": "."}, "callId": "offline-call-5"}
    ]:
        raise AssertionError(f"dynamic tool callback differs: {dynamic_calls!r}")
    return {
        "app_server_version": PROVIDER_VERSION,
        "network_namespace": os.readlink("/proc/self/ns/net"),
        "endpoint": f"http://127.0.0.1:{local.port}/v1/responses",
        "profile_config": config_text,
        "advertised_tools": tool_names,
        "thread_echo": thread_echo,
        "response_count": len(local.requests),
        "rejection_outputs": expected_outputs,
        "native_marker_created": marker_exists,
        "dynamic_tool_callbacks": dynamic_calls,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--host-netns", required=True)
    args = parser.parse_args()
    binary = Path(args.binary)
    if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
        raise SystemExit("binary must be an executable absolute path")
    result = asyncio.run(_run(binary, Path(args.root), args.host_netns))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
