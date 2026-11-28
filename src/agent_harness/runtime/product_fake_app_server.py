"""Fixed stdio AppServer fixture for the private offline Product composition.

Exact test-only wrapper modes exercise active cancellation, quota waits, and profile switching.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any

_THREAD_ID = "thr-offline-fixture"
_TURN_ID = "turn-offline-fixture"
_DEFAULT_USER_AGENT = "codex_cli_rs/0.0.0-fake (Fake; x86_64) fake"
_CANCEL_READY_FILE = ".agent-harness-offline-cancel-ready"
_CANCEL_INTERRUPT_FILE = ".agent-harness-offline-cancel-interrupted"
_QUOTA_WAIT_RELEASE_FILE = ".agent-harness-offline-quota-released"
_QUOTA_WAIT_OBSERVED_FILE = ".agent-harness-offline-quota-observed"
_QUOTA_WAIT_ERROR_FILE = ".agent-harness-offline-quota-error"
_QUOTA_WAIT_UNKNOWN_FILE = ".agent-harness-offline-quota-unknown"
_CHECKPOINT_RESTART_GATE_FILE = ".agent-harness-offline-checkpoint-restart-gate"
_CHECKPOINT_RESTART_RELEASE_FILE = ".agent-harness-offline-checkpoint-restart-release"
_TURN_START_RECEIVED_FILE = ".agent-harness-offline-turn-start-received"
_REVIEW_READY_FILE = ".agent-harness-offline-reviewer-ready"
_REVIEW_INTERRUPT_FILE = ".agent-harness-offline-reviewer-interrupt-seen"
_REVIEW_RELEASE_FILE = ".agent-harness-offline-reviewer-release"
_REVIEWER_APPROVE_DRAIN_TEST = False
_REVIEWER_THREAD = False
_WRITE_LOCK = threading.Lock()
_INTERRUPTED = threading.Event()
_WAITING_FOR_INTERRUPT = False
_CANCEL_WAIT_TEST = False
_PROFILE_SWITCH_TEST = False
_QUOTA_WAIT_TEST = False
_CHECKPOINT_RESTART_TEST = False
_TURN_START_ACK_LOSS_TEST = False
_TASK_WORKSPACE: str | None = None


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


def _profile_id() -> str:
    home = Path(os.environ["CODEX_HOME"])
    return home.parent.name


def _read_profile_marker(name: str, expected: bytes) -> bool:
    home = Path(os.environ["CODEX_HOME"])
    if not home.is_absolute():
        raise RuntimeError("fake AppServer CODEX_HOME must be absolute")
    try:
        descriptor = os.open(
            home / name,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
        )
    except FileNotFoundError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode) or os.read(descriptor, 64) != expected:
            raise RuntimeError("offline quota-wait fixture marker is invalid")
        return True
    finally:
        os.close(descriptor)


def _ensure_quota_wait_observed_marker() -> None:
    if _read_profile_marker(_QUOTA_WAIT_OBSERVED_FILE, b"available\n"):
        return
    home = Path(os.environ["CODEX_HOME"])
    try:
        descriptor = os.open(
            home / _QUOTA_WAIT_OBSERVED_FILE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
    except FileExistsError:
        if _read_profile_marker(_QUOTA_WAIT_OBSERVED_FILE, b"available\n"):
            return
        raise RuntimeError("offline quota-wait observation marker is invalid") from None
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(b"available\n")
        stream.flush()
        os.fsync(stream.fileno())


def _record_turn_start_request(request: dict[str, Any]) -> bool:
    """Persist the first turn/start request and return whether one was already recorded."""
    home = Path(os.environ["CODEX_HOME"])
    if not home.is_absolute():
        raise RuntimeError("fake AppServer CODEX_HOME must be absolute")
    marker_value = {"pid": os.getpid(), "request": request}
    payload = (
        json.dumps(marker_value, sort_keys=True, separators=(",", ":")).encode("ascii") + b"\n"
    )
    try:
        descriptor = os.open(
            home / _TURN_START_RECEIVED_FILE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
    except FileExistsError:
        marker = home / _TURN_START_RECEIVED_FILE
        marker_fd = os.open(marker, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            info = os.fstat(marker_fd)
            retained = os.read(marker_fd, 65537)
            stored = json.loads(retained)
            if (
                not stat.S_ISREG(info.st_mode)
                or len(retained) > 65536
                or not retained.endswith(b"\n")
                or not isinstance(stored, dict)
                or type(stored.get("pid")) is not int
                or stored["pid"] <= 0
                or not isinstance(stored.get("request"), dict)
                or stored["request"].get("method") != "turn/start"
            ):
                raise RuntimeError("offline turn-start marker is invalid")
            if stored["pid"] == os.getpid():
                raise RuntimeError(
                    "offline turn-start acknowledgement loss requires a fresh process"
                )
        finally:
            os.close(marker_fd)
        return True
    if len(payload) > 65536:
        os.close(descriptor)
        os.unlink(home / _TURN_START_RECEIVED_FILE)
        raise RuntimeError("offline turn-start request exceeds fixture bound")
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    directory_fd = os.open(home, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return False


def _hold_secondary_quota_observation() -> None:
    home = Path(os.environ["CODEX_HOME"])
    release = home / _CHECKPOINT_RESTART_RELEASE_FILE
    if _read_profile_marker(_CHECKPOINT_RESTART_RELEASE_FILE, b"released\n"):
        return
    gate = home / _CHECKPOINT_RESTART_GATE_FILE
    pending_gate = home / f"{_CHECKPOINT_RESTART_GATE_FILE}.pending"
    descriptor = os.open(
        pending_gate,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "wb") as stream:
        pid = os.getpid()
        with open(f"/proc/{pid}/stat", "rb") as proc_stat:
            stat_line = proc_stat.read(4096).decode("ascii")
        stat_fields = stat_line[stat_line.rfind(")") + 2 :].split()
        start_time = int(stat_fields[19])
        if start_time <= 0:
            raise RuntimeError("checkpoint-restart gate process identity is invalid")
        stream.write(f"{pid}:{start_time}\n".encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
    os.link(pending_gate, gate)
    pending_gate.unlink()
    directory_fd = os.open(home, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    while not release.exists():
        threading.Event().wait(0.01)
    if release.read_bytes() != b"released\n":
        raise RuntimeError("checkpoint-restart quota gate release marker is invalid")


def _hold_unacknowledged_turn_start() -> None:
    """Keep the fake AppServer alive until recovery stops its exact process-use unit."""
    threading.Event().wait()


def _write_fixture_file(cwd: str, name: str, content: str) -> None:
    root = Path(cwd)
    if (
        not root.is_absolute()
        or not root.is_dir()
        or name
        not in (
            "checkpoint.txt",
            "result.txt",
        )
    ):
        raise RuntimeError("offline Task fixture path is invalid")
    descriptor = os.open(
        root / name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content.encode("ascii"))


def _emit_fixture_message(thread_id: str, turn_id: str, message_id: str, text: str) -> None:
    _emit(
        {
            "method": "item/completed",
            "params": {
                "item": {"type": "agentMessage", "id": message_id, "text": text},
                "threadId": thread_id,
                "turnId": turn_id,
                "completedAtMs": 1,
            },
        }
    )


def _emit_fixture_completion(
    thread_id: str, turn_id: str, status: str, error: dict[str, str] | None = None
) -> None:
    _emit(
        {
            "method": "turn/completed",
            "params": {
                "threadId": thread_id,
                "turn": {"id": turn_id, "items": [], "status": status, "error": error},
            },
        }
    )


def _write_cancel_marker(name: str, content: bytes = b"ready\n") -> None:
    home = Path(os.environ["CODEX_HOME"])
    if not home.is_absolute():
        raise RuntimeError("fake AppServer CODEX_HOME must be absolute")
    descriptor = os.open(
        home / name,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)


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


def _complete_reviewer_turn() -> None:
    while not _read_profile_marker(_REVIEW_RELEASE_FILE, b"released\n"):
        threading.Event().wait(0.01)
    message = json.dumps(
        {
            "verdict": "APPROVE",
            "round_number": 1,
            "findings": [],
            "checks_reviewed": [],
            "criterion_evidence": [],
            "limits": [],
        }
    )
    _emit_fixture_message(_THREAD_ID, _TURN_ID, "reviewer-approve", message)
    _emit_fixture_completion(_THREAD_ID, _TURN_ID, "completed")


def _handle(request: dict[str, Any]) -> None:
    global _WAITING_FOR_INTERRUPT, _TASK_WORKSPACE, _REVIEWER_THREAD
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
        if _QUOTA_WAIT_TEST and _read_profile_marker(_QUOTA_WAIT_ERROR_FILE, b"error\n"):
            _emit(
                {
                    "id": request_id,
                    "error": {"code": -32001, "message": "offline quota observation error"},
                }
            )
            return
        if _CHECKPOINT_RESTART_TEST and _profile_id() == "profile.codex.secondary":
            _hold_secondary_quota_observation()
        unknown = _QUOTA_WAIT_TEST and _read_profile_marker(_QUOTA_WAIT_UNKNOWN_FILE, b"unknown\n")
        exhausted = (
            _QUOTA_WAIT_TEST
            and not unknown
            and not _read_profile_marker(_QUOTA_WAIT_RELEASE_FILE, b"released\n")
        )
        if _QUOTA_WAIT_TEST and not exhausted and not unknown:
            _ensure_quota_wait_observed_marker()
        _respond(
            request_id,
            {
                "rateLimits": {
                    "planType": "plus",
                    "limitId": "codex",
                    "primary": {
                        "usedPercent": 100 if exhausted else 1,
                        "windowDurationMins": 300,
                    },
                    "secondary": {
                        "usedPercent": 100 if exhausted else 2,
                        "windowDurationMins": 10080,
                    },
                    "credits": {"hasCredits": False, "unlimited": False},
                    "rateLimitReachedType": "rate_limit_reached" if exhausted else None,
                    "spendControlReached": False,
                },
                "ordinaryUsageAllowed": None if unknown else not exhausted,
                "accountId": (
                    f"offline-{_profile_id()}"
                    if _PROFILE_SWITCH_TEST or _QUOTA_WAIT_TEST
                    else "offline-fake-account"
                ),
            },
        )
    elif method == "config/read":
        _respond(request_id, {"config": {}, "origins": {}, "layers": _layers()})
    elif method == "thread/start":
        if _REVIEWER_APPROVE_DRAIN_TEST:
            from agent_harness.providers.codex.developer_tools_protocol import (
                is_canonical_developer_tool_definitions,
            )

            _REVIEWER_THREAD = is_canonical_developer_tool_definitions(
                params.get("dynamicTools"), read_only=True
            )
        cwd = params.get("cwd") or os.getcwd()
        if _PROFILE_SWITCH_TEST or _QUOTA_WAIT_TEST:
            _TASK_WORKSPACE = cwd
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
                    "cliVersion": "0.0.0-fake",
                    "createdAt": 1,
                    "cwd": cwd,
                    "ephemeral": False,
                    "id": (
                        f"thr-{_profile_id()}"
                        if _PROFILE_SWITCH_TEST or _QUOTA_WAIT_TEST
                        else _THREAD_ID
                    ),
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
        if _TURN_START_ACK_LOSS_TEST and not _record_turn_start_request(request):
            _hold_unacknowledged_turn_start()
            return
        profile_id = _profile_id() if _PROFILE_SWITCH_TEST or _QUOTA_WAIT_TEST else None
        thread_id = f"thr-{profile_id}" if profile_id is not None else _THREAD_ID
        turn_id = f"turn-{profile_id}" if profile_id is not None else _TURN_ID
        if _QUOTA_WAIT_TEST and not _read_profile_marker(_QUOTA_WAIT_OBSERVED_FILE, b"available\n"):
            raise RuntimeError("quota-wait fake turn requires a fresh available observation")
        _respond(request_id, {"turn": {"id": turn_id, "items": [], "status": "inProgress"}})
        if _PROFILE_SWITCH_TEST:
            cwd = _TASK_WORKSPACE
            if cwd is None:
                raise RuntimeError("profile-switch fixture has no retained Task workspace")
            if profile_id == "profile.codex":
                _write_fixture_file(cwd, "checkpoint.txt", "checkpoint before quota switch\n")
                _emit_fixture_message(
                    thread_id, turn_id, "msg-primary", "Created a safe checkpoint before quota."
                )
                _emit_fixture_completion(
                    thread_id,
                    turn_id,
                    "failed",
                    {"message": "usage limit", "codexErrorInfo": "usageLimitExceeded"},
                )
            elif profile_id == "profile.codex.secondary":
                checkpoint = Path(cwd) / "checkpoint.txt"
                if checkpoint.read_text(encoding="ascii") != "checkpoint before quota switch\n":
                    raise RuntimeError("secondary fake profile did not receive the checkpoint")
                _write_fixture_file(cwd, "result.txt", "completed after profile switch\n")
                _emit_fixture_message(
                    thread_id, turn_id, "msg-secondary", "Completed after switching profiles."
                )
                _emit_fixture_completion(thread_id, turn_id, "completed")
            else:
                raise RuntimeError("offline profile-switch fixture selected an unknown profile")
            return
        if _QUOTA_WAIT_TEST:
            cwd = _TASK_WORKSPACE
            if cwd is None:
                raise RuntimeError("quota-wait fixture has no retained Task workspace")
            _write_fixture_file(cwd, "result.txt", "completed after quota wait\n")
            _emit_fixture_message(
                thread_id, turn_id, "msg-quota-wait", "Quota became available after a fresh check."
            )
            _emit_fixture_completion(thread_id, turn_id, "completed")
            return
        if _REVIEWER_APPROVE_DRAIN_TEST and _profile_id() == "profile.codex" and _REVIEWER_THREAD:
            _WAITING_FOR_INTERRUPT = True
            _write_cancel_marker(
                _REVIEW_READY_FILE, f"{os.getpid()}:{_THREAD_ID}:{_TURN_ID}\n".encode("ascii")
            )
            threading.Thread(target=_complete_reviewer_turn, daemon=True).start()
            return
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
        if _WAITING_FOR_INTERRUPT and _REVIEWER_APPROVE_DRAIN_TEST:
            _write_cancel_marker(
                _REVIEW_INTERRUPT_FILE, f"{os.getpid()}:{_THREAD_ID}:{_TURN_ID}\n".encode("ascii")
            )
            return
        if _WAITING_FOR_INTERRUPT:
            _write_cancel_marker(_CANCEL_INTERRUPT_FILE)
            _INTERRUPTED.set()
            return
        _emit_interrupted_turn()
    else:
        _emit({"id": request_id, "error": {"code": -32601, "message": "method not found"}})


def main() -> None:
    global _CANCEL_WAIT_TEST, _PROFILE_SWITCH_TEST, _QUOTA_WAIT_TEST
    global _CHECKPOINT_RESTART_TEST, _TURN_START_ACK_LOSS_TEST, _REVIEWER_APPROVE_DRAIN_TEST
    if sys.argv[1:2] == ["--offline-cancel-test"]:
        _CANCEL_WAIT_TEST = True
        del sys.argv[1]
    elif sys.argv[1:2] == ["--offline-profile-switch-test"]:
        _PROFILE_SWITCH_TEST = True
        del sys.argv[1]
    elif sys.argv[1:2] == ["--offline-quota-wait-test"]:
        _QUOTA_WAIT_TEST = True
        del sys.argv[1]
    elif sys.argv[1:2] == ["--offline-checkpoint-restart-test"]:
        _PROFILE_SWITCH_TEST = True
        _CHECKPOINT_RESTART_TEST = True
        del sys.argv[1]
    elif sys.argv[1:2] == ["--offline-turn-start-ack-loss-test"]:
        _TURN_START_ACK_LOSS_TEST = True
        del sys.argv[1]
    elif sys.argv[1:2] == ["--offline-reviewer-approve-drain-test"]:
        _REVIEWER_APPROVE_DRAIN_TEST = True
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
