"""codex-profile commands against the offline fake App Server (no real Codex process)."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from codex_credential_support import break_eligibility, seed_eligible

from agent_harness.control_plane import codex_profile_commands
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.credential_eligibility import (
    CredentialNotEligibleError,
    require_eligible_credential,
)
from agent_harness.providers.codex.credential_store import CodexCredentialStore
from agent_harness.providers.codex.credential_verifier import CodexAppServerCredentialVerifier
from agent_harness.providers.codex.launch import ProfileLock
from agent_harness.providers.codex.profile_home import prepare_profile_home

FAKE = Path(__file__).resolve().parents[1] / "codex_quota_fake_server.py"
FAST = ClientLimits(
    default_call_timeout=2.0,
    handshake_timeout=5.0,
    close_grace=0.3,
    term_wait=0.5,
    kill_wait=3.0,
    exit_drain=0.1,
)
SCENARIO: dict[str, Any] = {
    "userAgent": "codex_cli_rs/0.0.0-fake (fake)",
    "account": {"type": "chatgpt", "planType": "plus"},
    "rateLimits": {
        "rateLimits": {
            "planType": "plus",
            "limitId": "codex",
            "primary": {"usedPercent": 10, "windowDurationMins": 300},
            "secondary": {"usedPercent": 20, "windowDurationMins": 10080},
            "credits": {"hasCredits": False, "unlimited": False, "balance": None},
            "rateLimitReachedType": None,
        },
        "ordinaryUsageAllowed": True,
        "accountId": "acct-123",
    },
}


def _factory(tmp_path: Path, scenario: dict[str, Any]) -> Any:
    (tmp_path / "scenario.json").write_text(json.dumps(scenario))
    wrapper = tmp_path / "fake-codex"
    wrapper.write_text(
        f"#!/bin/sh\nexec {sys.executable} -I {FAKE} --scenario {tmp_path / 'scenario.json'}\n"
    )
    wrapper.chmod(0o755)

    def make(root: Path, profile_id: str, lock: ProfileLock) -> CodexAppServerCredentialVerifier:
        del profile_id
        return CodexAppServerCredentialVerifier(
            codex_binary=wrapper, profiles_root=root, lock=lock, limits=FAST
        )

    return make


def _run(
    capsys: pytest.CaptureFixture[str], root: Path, command: str, factory: Any
) -> dict[str, Any]:
    argv = [command, "p1", "--profiles-root", str(root), "--codex-binary", "/unused/codex"]
    codex_profile_commands.run(argv, verifier_factory=factory)
    return json.loads(capsys.readouterr().out)  # type: ignore[no-any-return]


def test_observe_then_verify_restores_quarantined_profile_to_eligible(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "p1")
    break_eligibility(root, "p1", "QUARANTINED")
    factory = _factory(tmp_path, SCENARIO)
    assert _run(capsys, root, "observe", factory)["data"]["state"] == "PRESENT_UNVERIFIED"
    out = _run(capsys, root, "verify", factory)
    assert out["data"]["outcome"] == "SUCCESS" and out["data"]["state"] == "ELIGIBLE"
    layout = prepare_profile_home(root, "p1")
    assert CodexCredentialStore.open_existing(layout.profile_dir, "p1").read().state == "ELIGIBLE"
    require_eligible_credential(root, "p1", operation="TASK")


def test_verify_reports_metered_billing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "p1")
    break_eligibility(root, "p1", "PRESENT_UNVERIFIED")
    scenario = deepcopy(SCENARIO)
    scenario["rateLimits"]["rateLimits"]["credits"]["hasCredits"] = True

    out = _run(capsys, root, "verify", _factory(tmp_path, scenario))

    assert out["data"]["outcome"] == "BILLING_UNKNOWN"
    assert out["data"]["observed_billing"] == "METERED"


def test_verify_accepts_any_cli_version_and_refuses_unauthorized(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "p1")
    break_eligibility(root, "p1", "PRESENT_UNVERIFIED")
    other = _factory(tmp_path, {**SCENARIO, "userAgent": "codex_cli_rs/1.2.3-other (fake)"})
    out = _run(capsys, root, "verify", other)
    assert out["data"]["outcome"] == "SUCCESS" and out["data"]["state"] == "ELIGIBLE"
    break_eligibility(root, "p1", "PRESENT_UNVERIFIED")
    nobody = _factory(tmp_path, {**SCENARIO, "account": None, "requiresOpenaiAuth": True})
    out = _run(capsys, root, "verify", nobody)
    assert out["data"]["outcome"] == "UNAUTHORIZED" and out["data"]["state"] == "QUARANTINED"
    with pytest.raises(CredentialNotEligibleError):
        require_eligible_credential(root, "p1", operation="TASK")
