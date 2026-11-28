"""Scriptable fake `codex app-server` used by the Codex client tests (stdlib only).

Wire format: one JSON object per line, no `jsonrpc` member. Behavior is selected by the
request method (`test/...`) so a test can drive every failure mode. Arguments:
  --log PATH         append every received line to PATH
  --init-delay S     delay the initialize response
  --init-error       answer initialize with a JSON-RPC error
  --no-init          never answer initialize
  --scenario PATH    codex mode: answer the Codex methods the adapter uses (account/read,
                     config/read, thread/start, turn/start, turn/interrupt) from a JSON script
  app-server, --strict-config, --listen URL are accepted and ignored (the real argv shape)

Codex-mode scenario keys (all optional): user_agent (initialize userAgent), account (object
or null), thread_id (thread/start ID; defaults to thr-1), requires_auth, layers
("generated" | "project" | "extra_user"), account_read/thread_start/turn_start
("ok" | "error" | "hang" | "exit"), effective (thread/start echo overrides),
notify_before_turn (notifications emitted before the thread/start result), turn (list of
steps: notify, item, server_request, await_reply, sleep, wait_interrupt, error, complete,
exit, hang, stderr, spawn_grandchild) and on_interrupt ("complete" | "ignore" | "exit").
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

_WRITE_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"ignore_stdin_close": False, "thread_id": "thr-1"}
DEFAULT_USER_AGENT = "codex_cli_rs/0.0.0-fake (Fake; x86_64) fake"
_THREAD_ID = "thr-1"
_TURN_ID = "turn-1"
_REPLIES: dict[Any, dict[str, Any]] = {}
_REPLY_CV = threading.Condition()
_INTERRUPTED = threading.Event()
_TURN_DONE = threading.Event()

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


def expand_cwd(value: Any) -> Any:
    """Expand the explicit fake-only {cwd} fixture token in nested event data."""
    if isinstance(value, str):
        return value.replace("{cwd}", str(_STATE.get("cwd", os.getcwd())))
    if isinstance(value, list):
        return [expand_cwd(item) for item in value]
    if isinstance(value, dict):
        return {key: expand_cwd(item) for key, item in value.items()}
    return value


def respond(request_id: Any, result: Any) -> None:
    emit({"id": request_id, "result": result})


def respond_error(request_id: Any, code: int, message: str) -> None:
    emit({"id": request_id, "error": {"code": code, "message": message}})


def spawn_grandchild(params: dict[str, Any]) -> dict[str, Any]:
    ready = params["readyFile"]
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    if params.get("newSession"):
        kwargs["start_new_session"] = True  # escapes the process group, not a cgroup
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


# ---- codex mode ---------------------------------------------------------------------------


def codex_config_layers(kind: str) -> list[dict[str, Any]]:
    home = os.environ["CODEX_HOME"]
    path = os.path.join(home, "config.toml")
    with open(path, "rb") as handle:
        content = tomllib.load(handle)
    user = {
        "name": {"type": "user", "file": path, "profile": None},
        "version": "v1",
        "config": content,
    }
    system = {
        "name": {"type": "system", "file": "/etc/codex/config.toml"},
        "version": "v1",
        "config": {},
    }
    layers = [system, user]
    if kind == "project":
        layers.append(
            {
                "name": {"type": "project", "dotCodexFolder": "/workspace/.codex"},
                "version": "v1",
                "config": {"approval_policy": "never"},
            }
        )
    elif kind == "extra_user":
        user["config"] = dict(content, approval_policy="never")
    return layers


def thread_start_result(params: dict[str, Any], scenario: dict[str, Any]) -> dict[str, Any]:
    cwd = params.get("cwd") or os.getcwd()
    effective = scenario.get("effective", {})
    return {
        "approvalPolicy": effective.get("approvalPolicy", params.get("approvalPolicy")),
        "approvalsReviewer": effective.get("approvalsReviewer", params.get("approvalsReviewer")),
        "cwd": effective.get("cwd", cwd),
        "model": params.get("model") or "fake-model",
        "modelProvider": "openai",
        "sandbox": effective.get(
            "sandbox", {"type": "workspaceWrite", "networkAccess": False, "writableRoots": [cwd]}
        ),
        "thread": {
            "cliVersion": "0.0.0-fake",
            "createdAt": 1,
            "cwd": cwd,
            "ephemeral": False,
            "id": scenario.get("thread_id", _THREAD_ID),
            "modelProvider": "openai",
            "preview": "",
            "projectId": None,
            "sessionId": "sess-1",
            "source": "appServer",
            "status": {"type": "idle"},
            "turns": [],
            "updatedAt": 1,
        },
    }


def turn_object(status: str, error: Any = None) -> dict[str, Any]:
    return {"id": _TURN_ID, "items": [], "status": status, "error": error}


def emit_turn_completed(status: str, error: Any = None) -> None:
    if _TURN_DONE.is_set():
        return
    _TURN_DONE.set()
    emit(
        {
            "method": "turn/completed",
            "params": {
                "threadId": _STATE.get("thread_id", _THREAD_ID),
                "turn": turn_object(status, error),
            },
        }
    )


def run_turn_steps(steps: list[dict[str, Any]], scenario: dict[str, Any]) -> None:
    for step in steps:
        op = step["op"]
        if op == "notify":
            emit({"method": step["method"], "params": step.get("params", {})})
        elif op == "item":
            item = expand_cwd(dict(step["item"]))
            emit(
                {
                    "method": "item/started" if step["phase"] == "started" else "item/completed",
                    "params": {
                        "item": item,
                        "threadId": _STATE.get("thread_id", _THREAD_ID),
                        "turnId": _TURN_ID,
                        "startedAtMs" if step["phase"] == "started" else "completedAtMs": 1,
                    },
                }
            )
        elif op == "server_request":
            params = {
                "threadId": _STATE.get("thread_id", _THREAD_ID),
                "turnId": _TURN_ID,
                "startedAtMs": 1,
            }
            params.update(expand_cwd(step.get("params", {})))
            emit({"id": step["id"], "method": step["method"], "params": params})
        elif op == "await_reply":
            deadline = time.monotonic() + step.get("timeout", 5)
            with _REPLY_CV:
                while step["id"] not in _REPLIES and time.monotonic() < deadline:
                    _REPLY_CV.wait(0.05)
                reply = _REPLIES.get(step["id"])
            if (
                step.get("write_on_accept") is not None
                and reply is not None
                and reply.get("result", {}).get("decision") == "accept"
            ):
                target = Path(_STATE["cwd"]) / step["write_on_accept"]["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(step["write_on_accept"]["text"], encoding="utf-8")
        elif op == "sleep":
            time.sleep(step["seconds"])
        elif op == "wait_interrupt":
            _INTERRUPTED.wait(step.get("timeout", 30))
        elif op == "error":
            emit({"method": "error", "params": step["params"]})
        elif op == "complete":
            emit_turn_completed(step.get("status", "completed"), step.get("error"))
        elif op == "exit":
            os._exit(step.get("code", 0))
        elif op == "hang":
            while True:
                time.sleep(1)
        elif op == "spawn_grandchild":
            info = spawn_grandchild(
                {"readyFile": step["readyFile"], "ignoreTerm": step.get("ignoreTerm")}
            )
            with open(step["pidFile"], "w", encoding="utf-8") as handle:
                handle.write(str(info["grandchild"]))
        elif op == "stderr":
            sys.stderr.write(step["text"])
            sys.stderr.flush()
        else:
            raise SystemExit(f"unknown step {op}")


def handle_codex_request(
    request_id: Any, method: str, params: dict[str, Any], scenario: dict[str, Any]
) -> bool:
    """Answer one Codex method; return False when the method is not a Codex method."""
    if method == "account/read":
        mode = scenario.get("account_read", "ok")
        if mode == "hang":
            return True
        if mode == "exit":
            os._exit(3)
        account = scenario.get("account", {"type": "chatgpt", "email": None, "planType": "plus"})
        respond(
            request_id,
            {"account": account, "requiresOpenaiAuth": bool(scenario.get("requires_auth"))},
        )
    elif method == "account/rateLimits/read":
        read_count = _STATE.get("rate_limits_read_count", 0)
        _STATE["rate_limits_read_count"] = read_count + 1
        read_modes = scenario.get("rate_limits_read_modes", [])
        mode = read_modes[read_count] if read_count < len(read_modes) else "ok"
        if mode == "hang":
            return True
        if mode == "error":
            respond_error(request_id, -32000, "rate limits unavailable")
            return True
        result = scenario.get(
            "rate_limits",
            {
                "rateLimits": {
                    "planType": "plus",
                    "limitId": "codex",
                    "primary": {"usedPercent": 1, "windowDurationMins": 300},
                    "secondary": {"usedPercent": 2, "windowDurationMins": 10080},
                    "credits": {"hasCredits": False, "unlimited": False},
                    "rateLimitReachedType": None,
                    "spendControlReached": False,
                },
                "ordinaryUsageAllowed": True,
                "accountId": "fake-account",
            },
        )
        if isinstance(result, list):
            result = result[min(read_count, len(result) - 1)] if result else None
        respond(request_id, result)
    elif method == "config/read":
        respond(
            request_id,
            {
                "config": {},
                "origins": {},
                "layers": codex_config_layers(scenario.get("layers", "generated")),
            },
        )
    elif method == "thread/start":
        mode = scenario.get("thread_start", "ok")
        if mode == "hang":
            return True
        if mode == "exit":
            os._exit(3)
        if mode == "error":
            respond_error(request_id, -32000, "thread refused")
        else:
            _STATE["cwd"] = params.get("cwd") or os.getcwd()
            _STATE["thread_id"] = scenario.get("thread_id", _THREAD_ID)
            for note in scenario.get("notify_before_turn", []):
                emit({"method": note["method"], "params": note.get("params", {})})
            respond(request_id, thread_start_result(params, scenario))
    elif method == "turn/start":
        mode = scenario.get("turn_start", "ok")
        if mode == "hang":
            return True
        if mode == "exit":
            os._exit(3)
        if mode == "error":
            respond_error(request_id, -32000, "turn refused")
            return True
        respond(request_id, {"turn": turn_object("inProgress")})
        steps = scenario.get("turn", [])
        threading.Thread(target=run_turn_steps, args=(steps, scenario), daemon=True).start()
    elif method == "turn/interrupt":
        respond(request_id, {})
        _INTERRUPTED.set()
        mode = scenario.get("on_interrupt", "complete")
        if mode == "complete":
            emit_turn_completed("interrupted")
        elif mode == "exit":
            os._exit(3)
    else:
        return False
    return True


def handle_request(request_id: Any, method: str, params: Any, args: dict[str, Any]) -> None:
    params = params or {}
    scenario = args["scenario"]
    if scenario is not None and handle_codex_request(request_id, method, params, scenario):
        return
    if method == "initialize":
        if args["no_init"]:
            return
        time.sleep(args["init_delay"])
        if args["init_error"]:
            respond_error(request_id, -32600, "initialize refused")
            return
        result: dict[str, Any] = {
            "userAgent": (args["scenario"] or {}).get(
                "user_agent", "fake/0" if args["scenario"] is None else DEFAULT_USER_AGENT
            ),
            "codexHome": "/fake",
            "platformFamily": "unix",
            "platformOs": "linux",
        }
        if result["userAgent"] is None:
            del result["userAgent"]
        respond(request_id, result)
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
    args: dict[str, Any] = {
        "log": None,
        "init_delay": 0.0,
        "init_error": False,
        "no_init": False,
        "scenario": None,
    }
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
        elif flag == "--scenario":
            with open(argv[index + 1], encoding="utf-8") as handle:
                args["scenario"] = json.load(handle)
            index += 2
        elif flag == "--listen":
            index += 2
        elif flag in ("app-server", "--strict-config"):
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
        elif "method" not in message and args["scenario"] is not None:
            with _REPLY_CV:
                _REPLIES[message["id"]] = message
                _REPLY_CV.notify_all()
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
