"""Opt-in live quota observation against an empty, unauthenticated profile.

Skipped unless AGENT_HARNESS_CODEX_BIN names a real codex binary and
AGENT_HARNESS_LIVE_CODEX=1 is set. Sends only initialize, initialized, config/read and
account/read to the real app-server; never a prompt, login or model turn.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_harness.providers.codex.quota import CodexQuotaSettings, observe_codex_quota

_BIN = os.environ.get("AGENT_HARNESS_CODEX_BIN")
_LIVE = os.environ.get("AGENT_HARNESS_LIVE_CODEX") == "1"

pytestmark = pytest.mark.skipif(
    not (_BIN and _LIVE),
    reason="requires AGENT_HARNESS_CODEX_BIN and AGENT_HARNESS_LIVE_CODEX=1",
)


async def test_empty_profile_reports_auth_required(tmp_path: Path) -> None:
    assert _BIN is not None
    root = tmp_path / "profiles"
    root.mkdir()
    settings = CodexQuotaSettings(Path(_BIN), root, "/usr/bin:/bin")
    result = await observe_codex_quota(settings, "live-quota")
    assert result.unknown_reason == "AUTH_REQUIRED"
    assert result.observation.availability == "UNKNOWN"
    assert result.observation.billing == "UNKNOWN"
    assert result.snapshot is None
    assert result.cli_version != ""
