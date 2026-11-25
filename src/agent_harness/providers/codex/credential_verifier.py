"""Non-turn Codex authentication verifier for `verify_authentication`.

Starts the pinned `codex app-server` in the profile's isolated home, sends only `initialize`
(the userAgent version must equal the pin), `initialized`, `config/read`, `account/read` and
`account/rateLimits/read` through the method policy, and maps the answer to one fixed outcome.
It never starts a thread or a turn, never logs in, and never reads auth.json. The caller holds
the profile lock. See docs/CODEX_SECRET_PROVISIONING_PROTOCOL.md.

Outcomes: SUCCESS (authenticated ChatGPT subscription account), UNAUTHORIZED (authentication
required or no account), BILLING_UNKNOWN (metered, unsupported or unresolved billing), FAILED
(version mismatch, process or protocol failure, changed auth file; the profile stays
PRESENT_UNVERIFIED), AMBIGUOUS (containment of the process could not be proven).
"""

from __future__ import annotations

import secrets
from pathlib import Path

from agent_harness.providers.codex.client import AppServerClient, ClientLimits, LaunchSpec
from agent_harness.providers.codex.identity import PROVIDER_VERSION
from agent_harness.providers.codex.launch import ProfileLock, ScopeLaunch, ScopeSettings
from agent_harness.providers.codex.method_policy import check_outgoing
from agent_harness.providers.codex.profile_home import (
    CodexAuthFileIdentity,
    CodexProfileHomeError,
    CodexProfileLayout,
    prepare_launch,
)
from agent_harness.providers.codex.quota import (
    CodexQuotaError,
    CodexQuotaResult,
    observe_started_client,
)


def outcome_for(result: CodexQuotaResult) -> str:
    """Map one read-only observation to a verification outcome (pure)."""
    if result.unknown_reason in ("AUTH_REQUIRED", "NO_ACCOUNT"):
        return "UNAUTHORIZED"
    if result.observation.billing != "SUBSCRIPTION_INCLUDED":
        return "BILLING_UNKNOWN"
    return "SUCCESS"


class CodexAppServerCredentialVerifier:
    """`CredentialVerifier` backed by one short-lived App Server; `scope=None` is test-only."""

    def __init__(
        self,
        *,
        codex_binary: Path,
        profiles_root: Path,
        lock: ProfileLock,
        path: str = "/usr/bin:/bin",
        scope: ScopeSettings | None = None,
        limits: ClientLimits | None = None,
        expected_cli_version: str = PROVIDER_VERSION,
    ) -> None:
        self._codex_binary = codex_binary
        self._profiles_root = profiles_root
        self._lock = lock
        self._path = path
        self._scope = scope
        self._limits = limits if limits is not None else ClientLimits()
        self._expected_cli_version = expected_cli_version
        # Account hash seen by the last verification (None when none was reported).
        self.observed_account_id_sha256: str | None = None
        # Read-only quota result of the last verification (None when the read did not run).
        self.observed_quota: CodexQuotaResult | None = None

    async def verify(
        self, layout: CodexProfileLayout, auth_file_identity: CodexAuthFileIdentity
    ) -> str:
        if not self._lock.held or self._lock.profile_id != layout.profile_id:
            return "FAILED"
        try:
            launch = prepare_launch(
                self._profiles_root, layout.profile_id, self._codex_binary, path=self._path
            )
        except (CodexProfileHomeError, OSError):
            return "FAILED"
        if launch.auth_file_identity != auth_file_identity:
            return "FAILED"
        scope = (
            ScopeLaunch(self._scope, self._lock, f"verify{secrets.token_hex(8)}")
            if self._scope is not None
            else None
        )
        spec = LaunchSpec(
            argv=launch.argv, env=launch.env, cwd=str(launch.layout.home), scope=scope
        )
        client: AppServerClient[object] = AppServerClient(
            spec, check_outgoing=check_outgoing, limits=self._limits
        )
        outcome = "FAILED"
        try:
            result = await observe_started_client(
                client, launch.layout, expected_cli_version=self._expected_cli_version
            )
            self.observed_quota = result
            outcome = outcome_for(result)
            snapshot = result.snapshot
            self.observed_account_id_sha256 = (
                snapshot.account_id_sha256 if snapshot is not None else None
            )
        except (CodexQuotaError, CodexProfileHomeError, OSError):
            outcome = "FAILED"
        finally:
            report = await client.close()
        if not getattr(report, "group_gone", False):
            return "AMBIGUOUS"
        return outcome


__all__ = ["CodexAppServerCredentialVerifier", "outcome_for"]
