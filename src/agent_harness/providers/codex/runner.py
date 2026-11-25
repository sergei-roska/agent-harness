"""ProductRunner composition for the scoped Codex app-server adapter.

This module only wires existing boundaries. It does not discover configuration, credentials,
homes, providers or a Codex executable version from the environment.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from agent_harness.contracts import AccountProfile, AgentDefinition, ConfigurationSnapshot
from agent_harness.contracts.providers import QuotaObservation
from agent_harness.control_plane.codex_quota_observation import record_runner_observation
from agent_harness.core.product_runner_types import (
    AdapterContext,
    AdapterFactory,
    BoundaryProof,
    CandidateAdmission,
    ProcessBoundary,
    ProductRunnerSettings,
    QuotaObserver,
    QuotaReading,
)
from agent_harness.providers.codex.adapter import (
    CodexAdapterSettings,
    CodexAppServerAdapter,
    CodexNonProviderError,
    CodexRoleEnforcementUnavailableError,
)
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.developer import (
    DeveloperControlSettings,
    selected_developer_policy,
)
from agent_harness.providers.codex.identity import PROVIDER_ID, PROVIDER_VERSION
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    LeftoverUnitError,
    ProfileBusy,
    ScopeSettings,
    acquire_profile,
)
from agent_harness.providers.codex.quota import (
    CodexQuotaBoundaryError,
    CodexQuotaResult,
    observe_codex_quota_owner,
    observe_codex_quota_scoped,
    scoped_quota_settings,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2
from agent_harness.roles.developer import DEVELOPER_ROLE_ID
from agent_harness.runtime.product_process_use_requests import OwnerProcessUsePort
from agent_harness.state.invocations import ProcessUseJournalStore

LIVE_VERIFICATION = {
    "0.166.0": {
        "evidence": "docs/research/CODEX_LIVE_VERIFICATION.md",
        "verified": (
            "initialize userAgent version and selected app-server response shapes",
            "approval round trip and process-group teardown on the earlier adapter",
            "pathname connection to the user bus is denied in one sandbox probe",
        ),
        "open": (
            "usage-limit and authentication failure signals",
            "current scoped and hardened adapter model-turn re-verification",
            "hardened sandbox exclude flags echoed by a real thread",
            "approved unsandboxed command and residual user-bus escape risk",
        ),
    }
}


class CodexCompositionRefused(ValueError):
    """The explicit Codex composition inputs are not within the verified table."""


def _require_developer_admission(
    control: DeveloperControlSettings | None,
    snapshot: ConfigurationSnapshot | None,
    agent: AgentDefinition,
    profile: AccountProfile,
) -> None:
    """Refuse a Developer Agent without its exact current pinned policy. Reads no quota."""
    if agent.role_id != DEVELOPER_ROLE_ID:
        return
    policy = (
        selected_developer_policy(control, snapshot, agent, profile)
        if control is not None and snapshot is not None
        else None
    )
    if policy is None:
        raise CodexRoleEnforcementUnavailableError(
            agent.role_id, agent.role_revision, profile.profile_id
        )


@dataclass(frozen=True)
class CodexRunnerSettings:
    """Explicit, Harness-owned process and profile settings for Codex composition."""

    codex_binary: Path
    profiles_root: Path
    path: str
    cli_version: str
    scope: ScopeSettings
    client_limits: ClientLimits = ClientLimits()
    developer_control: DeveloperControlSettings | None = None
    process_use_capsule: RecoveryCapsuleV2 | None = None
    process_use_journal: ProcessUseJournalStore | None = None

    def __post_init__(self) -> None:
        if self.cli_version not in LIVE_VERIFICATION:
            raise CodexCompositionRefused("Codex CLI version is not in the live-verification table")
        if not isinstance(self.codex_binary, Path) or not self.codex_binary.is_absolute():
            raise CodexCompositionRefused("codex_binary must be an explicit absolute Path")
        if not isinstance(self.profiles_root, Path) or not self.profiles_root.is_absolute():
            raise CodexCompositionRefused("profiles_root must be an explicit absolute Path")
        if not isinstance(self.path, str) or not self.path or "\x00" in self.path:
            raise CodexCompositionRefused("path must be explicit and non-empty")
        if not isinstance(self.scope, ScopeSettings):
            raise CodexCompositionRefused("Codex requires explicit ScopeSettings")
        if self.developer_control is not None and not isinstance(
            self.developer_control, DeveloperControlSettings
        ):
            raise CodexCompositionRefused(
                "developer_control must be explicit DeveloperControlSettings"
            )
        if (self.process_use_capsule is None) != (self.process_use_journal is None):
            raise CodexCompositionRefused(
                "process-use capsule and journal must be configured together"
            )


@dataclass(frozen=True)
class CodexRunnerComposition:
    """Ports and safe runner settings to pass to ProductRunner."""

    adapter_factory: AdapterFactory
    observe_quota: QuotaObserver
    process_boundary: ProcessBoundary
    runner_settings: ProductRunnerSettings
    candidate_admission: CandidateAdmission


def compose_codex_runner(
    settings: CodexRunnerSettings,
    *,
    profile_lookup: Callable[[str], AccountProfile | None] | None = None,
    account_hash_lookup: Callable[[str], str | None] | None = None,
) -> CodexRunnerComposition:
    """Build the scoped Codex ports without starting a process or observing quota."""

    if settings.cli_version != PROVIDER_VERSION:
        raise CodexCompositionRefused("Codex CLI version does not match the adapter protocol pin")

    def checked_profile(
        profile_id: str, *, expected: AccountProfile | None = None
    ) -> AccountProfile:
        if profile_lookup is None:
            raise CodexCompositionRefused("Codex profile credential preflight is unavailable")
        try:
            profile = profile_lookup(profile_id)
        except Exception:
            raise CodexCompositionRefused("Codex profile credential preflight failed") from None
        if (
            type(profile) is not AccountProfile
            or profile.profile_id != profile_id
            or profile.provider_id != PROVIDER_ID
            or (expected is not None and profile != expected)
        ):
            raise CodexCompositionRefused("Codex profile credential binding is not current")
        if profile.credential_ref is not None:
            raise CodexCompositionRefused("Codex credential references are unsupported")
        return profile

    def adapter_factory(context: AdapterContext) -> CodexAppServerAdapter:
        if (
            context.agent.provider_id != PROVIDER_ID
            or context.profile.provider_id != PROVIDER_ID
            or context.agent.profile_id != context.profile.profile_id
        ):
            raise CodexCompositionRefused("selected Agent and Profile are not Codex lineage")
        checked_profile(context.profile.profile_id, expected=context.profile)
        _require_developer_admission(
            settings.developer_control, context.snapshot, context.agent, context.profile
        )
        expected_account_hash = None
        if account_hash_lookup is not None:
            try:
                expected_account_hash = account_hash_lookup(context.profile.profile_id)
            except Exception:
                raise CodexCompositionRefused("Codex account hash lookup failed") from None
        return CodexAppServerAdapter(
            CodexAdapterSettings(
                codex_binary=settings.codex_binary,
                profiles_root=settings.profiles_root,
                path=settings.path,
                workspace_resolver=context.workspace_resolver,
                scope=settings.scope,
                client_limits=settings.client_limits,
                developer_control=settings.developer_control,
                process_use_capsule=settings.process_use_capsule,
                process_use_journal=settings.process_use_journal,
                owner_process_use_port=cast(
                    OwnerProcessUsePort | None, context.owner_process_use_port
                ),
                expected_account_id_sha256=expected_account_hash,
            )
        )

    def candidate_admission(
        snapshot: ConfigurationSnapshot, agent: AgentDefinition, profile: AccountProfile
    ) -> None:
        _require_developer_admission(settings.developer_control, snapshot, agent, profile)

    async def observe_quota(
        profile_id: str,
        *,
        owner_process_use_port: OwnerProcessUsePort | None = None,
        owner_process_use_observation_id: str | None = None,
    ) -> QuotaReading:
        checked_profile(profile_id)
        expected_hash = account_hash_lookup(profile_id) if account_hash_lookup is not None else None
        owner_mode = (
            owner_process_use_port is not None,
            owner_process_use_observation_id is not None,
        )
        if owner_mode[0] != owner_mode[1]:
            raise CodexQuotaBoundaryError(
                "owner quota port and observation ID must be supplied together"
            )

        def record_observation(result: CodexQuotaResult) -> None:
            # Runs under the held profile lock. Only a version-matched read is trusted and stored.
            if result.cli_version == settings.cli_version:
                record_runner_observation(settings.profiles_root / profile_id, result)

        quota_settings = scoped_quota_settings(
            settings.codex_binary,
            settings.profiles_root,
            settings.path,
            scope=settings.scope,
            limits=settings.client_limits,
            process_use_capsule=settings.process_use_capsule,
            process_use_journal=settings.process_use_journal,
            expected_account_id_sha256=expected_hash,
            observation_sink=record_observation,
        )
        if owner_mode[0]:
            assert owner_process_use_port is not None
            assert owner_process_use_observation_id is not None
            result = await observe_codex_quota_owner(
                quota_settings,
                profile_id,
                owner_process_use_observation_id,
                owner_process_use_port,
            )
        else:
            result = await observe_codex_quota_scoped(quota_settings, profile_id)
        if result.cli_version != settings.cli_version:
            return QuotaReading(
                observation=QuotaObservation(
                    availability="UNKNOWN",
                    observed_at=result.observed_at,
                    billing="UNKNOWN",
                )
            )
        snapshot = result.snapshot
        if snapshot is None:
            return QuotaReading(observation=result.observation)
        windows = [snapshot.primary, snapshot.secondary]
        for bucket in snapshot.buckets:
            windows.extend((bucket.primary, bucket.secondary))
        percentages = [window.used_percent for window in windows if window is not None]
        return QuotaReading(
            observation=result.observation,
            max_used_percent=max(percentages) if percentages else None,
            account_id_sha256=snapshot.account_id_sha256,
        )

    async def process_boundary(profile_id: str) -> BoundaryProof:
        lock = None
        try:
            acquired = await acquire_profile(settings.scope, settings.profiles_root, profile_id)
            if isinstance(acquired, ProfileBusy):
                return BoundaryProof(empty=False, detail="profile lock is busy")
            lock = acquired
            return BoundaryProof(empty=True, detail="profile units cleared under profile lock")
        except (LaunchBoundaryUnavailableError, LeftoverUnitError):
            return BoundaryProof(empty=False, detail="profile boundary could not be proven")
        finally:
            if lock is not None:
                lock.release()

    return CodexRunnerComposition(
        adapter_factory=adapter_factory,
        observe_quota=observe_quota,
        process_boundary=process_boundary,
        runner_settings=ProductRunnerSettings(
            max_unverified_failure_retries=1,
            non_provider_errors=(CodexNonProviderError,),
        ),
        candidate_admission=candidate_admission,
    )
