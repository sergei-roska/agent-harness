"""Opt-in live check of the generated Codex profile home.

Skipped unless AGENT_HARNESS_CODEX_BIN names a real codex binary and
AGENT_HARNESS_LIVE_CODEX=1 is set. Sends only
initialize, initialized and config/read; never a prompt, thread, turn or login.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path

import pytest

from agent_harness.providers.codex.method_policy import check_outgoing
from agent_harness.providers.codex.profile_home import (
    DISABLED_FEATURES,
    prepare_launch,
    validate_config_read_layers,
)

_BIN = os.environ.get("AGENT_HARNESS_CODEX_BIN")
_LIVE = os.environ.get("AGENT_HARNESS_LIVE_CODEX") == "1"

pytestmark = pytest.mark.skipif(
    not (_BIN and _LIVE),
    reason="requires AGENT_HARNESS_CODEX_BIN and AGENT_HARNESS_LIVE_CODEX=1",
)

_TIMEOUT = 30.0


def _reader(stream: object, out: queue.Queue[str | None]) -> None:
    for line in stream:  # type: ignore[attr-defined]
        out.put(line)
    out.put(None)


def test_generated_home_is_accepted_and_reported_by_config_read(tmp_path: Path) -> None:
    assert _BIN is not None
    root = tmp_path / "profiles"
    root.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    spec = prepare_launch(root, "live-check", Path(_BIN), path="/usr/bin:/bin")
    proc = subprocess.Popen(
        spec.argv,
        env=dict(spec.env),
        cwd=work,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=_reader, args=(proc.stdout, lines), daemon=True).start()
    stderr_lines: queue.Queue[str | None] = queue.Queue()
    threading.Thread(target=_reader, args=(proc.stderr, stderr_lines), daemon=True).start()

    def send(message: dict[str, object]) -> None:
        method = message["method"]
        params = message.get("params")
        assert check_outgoing(method, params if isinstance(params, dict) else None).allowed
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    responses: dict[int, dict[str, object]] = {}
    try:
        send(
            {
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "harness-live-check", "version": "0"}},
            }
        )
        send({"method": "initialized"})
        send({"id": 2, "method": "config/read", "params": {"includeLayers": True}})
        while len(responses) < 2:
            line = lines.get(timeout=_TIMEOUT)
            assert line is not None, "app-server exited before answering (strict-config?)"
            message = json.loads(line)
            if "id" in message and ("result" in message or "error" in message):
                responses[message["id"]] = message
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    assert "error" not in responses[1], responses[1]
    assert "error" not in responses[2], responses[2]
    assert responses[1]["result"]["codexHome"] == str(spec.layout.codex_home)  # type: ignore[index]
    result = responses[2]["result"]
    config = result["config"]  # type: ignore[index]
    assert config["approval_policy"] == "on-request"
    assert config["sandbox_mode"] == "workspace-write"
    assert config["sandbox_workspace_write"]["network_access"] is False
    assert config["sandbox_workspace_write"]["exclude_slash_tmp"] is True
    assert config["sandbox_workspace_write"]["exclude_tmpdir_env_var"] is True
    assert config["skills"] == {"bundled": {"enabled": False}}
    assert config["web_search"] == "disabled"
    assert config["analytics"] == {"enabled": False}
    assert config["cli_auth_credentials_store"] == "file"
    assert config["project_doc_max_bytes"] == 0
    assert config["project_root_markers"] == []
    assert config["mcp_servers"] == {}
    assert config["profiles"] == {}
    assert config["instructions"] is None
    assert config["developer_instructions"] is None
    for name in DISABLED_FEATURES:
        assert config["features"][name] is False, name
    validate_config_read_layers(result, spec.layout)  # type: ignore[arg-type]
    assert proc.returncode == 0
