"""Fixed stdio AppServer fixture for the private offline Product composition.

One explicit test-only wrapper mode holds a turn until the Product owner interrupts it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any

_THREAD_ID = "thr-offline-fixture"
_TURN_ID = "turn-offline-fixture"
_DEFAULT_USER_AGENT = "codex_cli_rs/0.166.0 (Fake; x86_64) fake"
_CANCEL_READY_FILE = ".agent-harness-offline-cancel-ready"
_CANCEL_INTERRUPT_FILE = ".agent-harness-offline-cancel-interrupted"
_WRITE_LOCK = threading.Lock()
_INTERRUPTED = threading.Event()
_WAITING_FOR_INTERRUPT = False
_CANCEL_WAIT_TEST = False


def _emit(value: dict[str, Any]) -> None:
    with _WRITE_LOCK:
        sys.stdout.buffer.write(json.dumps(value, separators=(",", ":")).encode("ascii") + b"\n")
        sys.stdout.buffer.flush()


def _respond(request_id: Any, result: Any) -> None:
    _emit({"id": request_id, "result": result})


def _layers() -> list[dict[str, Any]]:
    path = os.path.join(os.environ["CODEX_HOME"], "config.toml")
    with open(path, "rb") as stream:
        config = tomllib.load(stream)
    return [
        {
            "name": {"type": "system", "file": "/etc/codex/config.toml"},
            "version": "v1",
            "config": {},
        },
        {
            "name": {"type": "user", "file": path, "profile": None},
            "version": "v1",
            "config": config,
        },
    ]


def _effective_sandbox(requested: Any, cwd: str) -> dict[str, Any]:
    if requested == "workspace-write":
        return {
            "type": "workspaceWrite",
            "networkAccess": False,
            "excludeSlashTmp": True,
            "excludeTmpdirEnvVar": True,
            "writableRoots": [cwd],
        }
    if requested == "read-only":
        return {"type": "readOnly", "networkAccess": False}
    return {"type": "unsupported"}


def _write_cancel_marker(name: str) -> None:
    home = Path(os.environ["CODEX_HOME"])
    if not home.is_absolute():
        raise RuntimeError("fake AppServer CODEX_HOME must be absolute")
    descriptor = os.open(
        home / name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(b"ready\n")


def _emit_interrupted_turn() -> None:
    _emit(
        {
            "method": "turn/completed",
            "params": {
                "threadId": _THREAD_ID,
                "turn": {
                    "id": _TURN_ID,
                    "items": [],
                    "status": "interrupted",
                    "error": None,
                },
            },
        }
    )


def _complete_cancel_wait_turn() -> None:
    global _WAITING_FOR_INTERRUPT
    _INTERRUPTED.wait()
    _WAITING_FOR_INTERRUPT = False
    _emit_interrupted_turn()


def _handle(request: dict[str, Any]) -> None:
    global _WAITING_FOR_INTERRUPT
    request_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}
    if method == "initialize":
        _respond(
            request_id,
            {
                "userAgent": _DEFAULT_USER_AGENT,
                "capabilities": {"experimentalApi": False},
            },
        )
    elif method == "account/read":
        _respond(
            request_id,
            {
                "account": {"type": "chatgpt", "email": None, "planType": "plus"},
                "requiresOpenaiAuth": False,
            },
        )
    elif method == "account/rateLimits/read":
        _respond(
            request_id,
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
                "accountId": "offline-fake-account",
            },
        )
    elif method == "config/read":
        _respond(request_id, {"config": {}, "origins": {}, "layers": _layers()})
    elif method == "thread/start":
        cwd = params.get("cwd") or os.getcwd()
        _respond(
            request_id,
            {
                "approvalPolicy": params.get("approvalPolicy"),
                "approvalsReviewer": params.get("approvalsReviewer"),
                "cwd": cwd,
                "model": params.get("model") or "fake-model",
                "modelProvider": "openai",
                "sandbox": _effective_sandbox(params.get("sandbox"), cwd),
                "thread": {
                    "cliVersion": "0.166.0",
                    "createdAt": 1,
                    "cwd": cwd,
                    "ephemeral": False,
                    "id": _THREAD_ID,
                    "modelProvider": "openai",
                    "preview": "",
                    "projectId": None,
                    "sessionId": "offline-fixture-session",
                    "source": "appServer",
                    "status": {"type": "idle"},
                    "turns": [],
                    "updatedAt": 1,
                },
            },
        )
    elif method == "turn/start":
        _respond(request_id, {"turn": {"id": _TURN_ID, "items": [], "status": "inProgress"}})
        if _CANCEL_WAIT_TEST:
            _WAITING_FOR_INTERRUPT = True
            _INTERRUPTED.clear()
            _write_cancel_marker(_CANCEL_READY_FILE)
            threading.Thread(target=_complete_cancel_wait_turn, daemon=True).start()
            return
        _emit(
            {
                "method": "item/completed",
                "params": {
                    "item": {
                        "type": "agentMessage",
                        "id": "offline-message",
                        "text": "Offline fake completed.",
                    },
                    "threadId": _THREAD_ID,
                    "turnId": _TURN_ID,
                    "completedAtMs": 1,
                },
            }
        )
        _emit(
            {
                "method": "turn/completed",
                "params": {
                    "threadId": _THREAD_ID,
                    "turn": {"id": _TURN_ID, "items": [], "status": "completed", "error": None},
                },
            }
        )
    elif method == "turn/interrupt":
        _respond(request_id, {})
        if _WAITING_FOR_INTERRUPT:
            _write_cancel_marker(_CANCEL_INTERRUPT_FILE)
            _INTERRUPTED.set()
            return
        _emit_interrupted_turn()
    else:
        _emit({"id": request_id, "error": {"code": -32601, "message": "method not found"}})


def main() -> None:
    global _CANCEL_WAIT_TEST
    if sys.argv[1:2] == ["--offline-cancel-test"]:
        _CANCEL_WAIT_TEST = True
        del sys.argv[1]
    for raw in sys.stdin.buffer:
        try:
            message = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if isinstance(message, dict) and "method" in message and "id" in message:
            _handle(message)


if __name__ == "__main__":
    main()
