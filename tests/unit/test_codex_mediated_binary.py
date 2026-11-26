from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(
    not os.environ.get("AGENT_HARNESS_OFFLINE_CODEX_BIN"),
    reason="set AGENT_HARNESS_OFFLINE_CODEX_BIN to opt into the offline Codex binary probe",
)
def test_real_codex_binary_refuses_native_tools_and_dispatches_fixed_tool(
    tmp_path: Path,
) -> None:
    binary_value = os.environ["AGENT_HARNESS_OFFLINE_CODEX_BIN"]
    binary = Path(binary_value)
    if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
        pytest.fail("AGENT_HARNESS_OFFLINE_CODEX_BIN must name an executable absolute path")
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        pytest.fail("bwrap is required to isolate the offline Codex probe from external network")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tmp_path / "profile-root").mkdir()
    probe = Path(__file__).parents[1] / "codex_offline_model_probe.py"
    command = [
        bwrap,
        "--unshare-net",
        "--die-with-parent",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--bind",
        str(tmp_path),
        str(tmp_path),
        "--chdir",
        str(workspace),
        sys.executable,
        str(probe),
        "--binary",
        str(binary),
        "--root",
        str(tmp_path),
        "--host-netns",
        os.readlink("/proc/self/ns/net"),
    ]
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(Path(__file__).parents[2] / "src")},
    )
    assert completed.returncode == 0, completed.stderr[-4000:]
    evidence = json.loads(completed.stdout)
    assert evidence["app_server_version"] == "0.0.0-fake"
    assert evidence["thread_echo"]["approvalPolicy"] == "on-request"
    assert evidence["thread_echo"]["approvalsReviewer"] == "user"
    assert evidence["thread_echo"]["cwd"] == str(tmp_path / "workspace")
    assert evidence["thread_echo"]["sandbox"] == {
        "type": "readOnly",
        "networkAccess": False,
    }
    assert evidence["native_marker_created"] is False
    assert evidence["response_count"] == 7
    assert evidence["rejection_outputs"] == [
        "unsupported call: exec_command",
        "unsupported call: apply_patch",
        "unsupported call: view_image",
        "unsupported call: shell_command",
        "unsupported call: write_stdin",
    ]
    assert evidence["dynamic_tool_callbacks"] == [
        {
            "tool": "harness_list_files",
            "arguments": {"path": "."},
            "callId": "offline-call-5",
        }
    ]
    assert set(evidence["advertised_tools"]) == {
        "harness_list_files",
        "harness_read_file",
        "harness_write_file",
        "harness_replace_in_file",
        "harness_mkdir",
        "harness_run_command",
        "request_user_input",
    }
