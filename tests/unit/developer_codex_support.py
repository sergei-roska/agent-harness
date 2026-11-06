"""Approved Developer source and explicit offline policy setup for Codex tests."""

from __future__ import annotations

from pathlib import Path

from codex_runner_support import CodexRunnerEnv, build_codex_env

from agent_harness.core.command_sandbox import CommandSpec
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.roles import developer_role


def build_developer_codex_env(
    tmp_path: Path,
    *,
    files: WorkspaceFilePolicy | None = None,
    commands: tuple[CommandSpec, ...] = (),
) -> CodexRunnerEnv:
    return build_codex_env(
        tmp_path,
        role_definition=developer_role(),
        developer_control_enabled=True,
        developer_file_policy=files,
        developer_commands=commands,
    )
