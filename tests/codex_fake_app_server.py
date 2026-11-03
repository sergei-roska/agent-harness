"""Scriptable fake `codex app-server` used by the Codex client tests (stdlib only).

Wire format: one JSON object per line, no `jsonrpc` member. Behavior is selected by the
request method (`test/...`) so a test can drive every failure mode. Arguments:
  --log PATH         append every received line to PATH
  --init-delay S     delay the initialize response
  --init-error       answer initialize with a JSON-RPC error
  --no-init          never answer initialize
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any

_WRITE_LOCK = threading.Lock()
_STATE = {"ignore_stdin_close": False}

_GRANDCHILD_CODE = (
    "import signal, sys, time, pathlib\n"
    "if sys.argv[2] == '1':\n"
    "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "pathlib.Path(sys.argv[1]).write_text('ready')\n"
    "while True:\n"
    "    time.sleep(1)\n"
)


def emit_raw(data: bytes) -> None:
    with _WRITE_LOCK:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()


def emit(obj: dict[str, Any]) -> None:
    emit_raw(json.dumps(obj).encode("ascii") + b"\n")


def respond(request_id: Any, result: Any) -> None:
    emit({"id": request_id, "result": result})


def respond_error(request_id: Any, code: int, message: str) -> None:
    emit({"id": request_id, "error": {"code": code, "message": message}})


def spawn_grandchild(params: dict[str, Any]) -> dict[str, Any]:
    ready = params["readyFile"]
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    if not params.get("inheritPipes"):
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _GRANDCHILD_CODE,
            ready,
            "1" if params.get("ignoreTerm") else "0",
        ],
        **kwargs,
    )
    deadline = time.monotonic() + 10
    while not os.path.exists(ready) and time.monotonic() < deadline:
        time.sleep(0.01)
    return {"grandchild": child.pid, "self": os.getpid()}


def handle_request(request_id: Any, method: str, params: Any, args: dict[str, Any]) -> None:
    params = params or {}
    if method == "initialize":
        if args["no_init"]:
            return
        time.sleep(args["init_delay"])
        if args["init_error"]:
            respond_error(request_id, -32600, "initialize refused")
            return
        respond(
            request_id,
            {
                "userAgent": "fake/0",
                "codexHome": "/fake",
                "platformFamily": "unix",
                "platformOs": "linux",
            },
        )
        emit({"method": "remoteControl/status/changed", "params": {"status": "disabled"}})
    elif method == "test/process":
        respond(
            request_id,
            {
                "env": dict(os.environ),
                "cwd": os.getcwd(),
                "pid": os.getpid(),
                "pgid": os.getpgid(0),
            },
        )
    elif method == "test/echo":
        respond(request_id, params)
    elif method == "test/delay":
        timer = threading.Timer(
            params["ms"] / 1000, respond, args=(request_id, params.get("value"))
        )
        timer.start()
    elif method == "test/error":
        respond_error(request_id, -32000, "boom")
    elif method == "test/notify":
        for index in range(params["count"]):
            emit({"method": "test/tick", "params": {"n": index}})
        respond(request_id, {"sent": params["count"]})
    elif method == "test/serverRequest":
        emit(
            {
                "id": params.get("id", "srv-1"),
                "method": params["method"],
                "params": params.get("params", {}),
            }
        )
        respond(request_id, {"sent": True})
    elif method == "test/raw":
        emit_raw(params["line"].encode("utf-8") + b"\n")
    elif method == "test/oversize":
        emit_raw(b"a" * params["bytes"] + b"\n")
    elif method == "test/hang":
        pass
    elif method == "test/exit":
        if params.get("stderr"):
            sys.stderr.write(params["stderr"])
            sys.stderr.flush()
        os._exit(params.get("code", 0))
    elif method == "test/respondThenExit":
        respond(request_id, {"last": True})
        os._exit(0)
    elif method == "test/stderr":
        sys.stderr.write("x" * params["bytes"])
        sys.stderr.flush()
        respond(request_id, {})
    elif method == "test/spawnGrandchild":
        respond(request_id, spawn_grandchild(params))
    elif method == "test/ignoreSigterm":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        respond(request_id, {})
    elif method == "test/ignoreStdinClose":
        _STATE["ignore_stdin_close"] = True
        respond(request_id, {})
    else:
        respond_error(request_id, -32601, "method not found")


def main() -> None:
    argv = sys.argv[1:]
    args: dict[str, Any] = {"log": None, "init_delay": 0.0, "init_error": False, "no_init": False}
    index = 0
    while index < len(argv):
        flag = argv[index]
        if flag == "--log":
            args["log"] = argv[index + 1]
            index += 2
        elif flag == "--init-delay":
            args["init_delay"] = float(argv[index + 1])
            index += 2
        elif flag == "--init-error":
            args["init_error"] = True
            index += 1
        elif flag == "--no-init":
            args["no_init"] = True
            index += 1
        else:
            raise SystemExit(f"unknown flag {flag}")
    log = open(args["log"], "a", encoding="utf-8") if args["log"] else None
    for raw in sys.stdin.buffer:
        if log is not None:
            log.write(raw.decode("utf-8"))
            log.flush()
        message = json.loads(raw)
        if "method" in message and "id" in message:
            handle_request(message["id"], message["method"], message.get("params"), args)
        elif "method" not in message:
            note: dict[str, Any] = {"id": message["id"]}
            note["error" if "error" in message else "result"] = message.get(
                "error", message.get("result")
            )
            emit({"method": "test/serverReply", "params": note})
    if _STATE["ignore_stdin_close"]:
        while True:
            time.sleep(1)
    os._exit(0)


if __name__ == "__main__":
    main()
