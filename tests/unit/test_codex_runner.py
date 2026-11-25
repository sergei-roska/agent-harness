"""Codex ProductRunner composition tests; all provider processes are patched or fake."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_codex_recovery_capsule import _make_v2_capsule

import agent_harness.providers.codex.launch as launch_module
import agent_harness.providers.codex.runner as runner_module
from agent_harness.contracts import AccountProfile, AgentDefinition, SecretReference
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.core.product_runner_types import AdapterContext
from agent_harness.providers.codex.adapter import (
    CodexAppServerAdapter,
    CodexRoleEnforcementUnavailableError,
)
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.providers.codex.launch import ProfileHolder, ProfileLock, ScopeSettings
from agent_harness.providers.codex.quota import (
    CodexQuotaBoundaryError,
    CodexQuotaError,
    CodexQuotaResult,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2
from agent_harness.providers.codex.runner import (
    CodexCompositionRefused,
    CodexRunnerSettings,
)
from agent_harness.providers.codex.runner import (
    compose_codex_runner as _compose_codex_runner,
)
from agent_harness.state.invocations import ProcessUseJournalStore

NOW = datetime(2026, 11, 4, tzinfo=UTC)


def settings(tmp_path: Path, *, version: str = "0.166.0") -> CodexRunnerSettings:
    return CodexRunnerSettings(
        codex_binary=tmp_path / "codex",
        profiles_root=tmp_path / "profiles",
        path="/usr/bin:/bin",
        cli_version=version,
        scope=ScopeSettings(),
    )


def _profile_lookup(profile_id: str) -> AccountProfile:
    return AccountProfile(
        profile_id=profile_id,
        revision=1,
        name="Codex",
        provider_id=PROVIDER_ID,
    )


def compose_codex_runner(settings: CodexRunnerSettings) -> Any:
    return _compose_codex_runner(settings, profile_lookup=_profile_lookup)


def context(
    tmp_path: Path,
    *,
    provider: str = PROVIDER_ID,
    role_id: str = "role.dev",
    role_revision: int = 1,
    agent_name: str = "Codex Agent",
) -> AdapterContext:
    profile = AccountProfile(
        profile_id="profile.codex",
        revision=1,
        name="Codex",
        provider_id=provider,
    )
    agent = AgentDefinition(
        agent_id="agent.codex",
        revision=1,
        name=agent_name,
        role_id=role_id,
        role_revision=role_revision,
        provider_id=provider,
        profile_id=profile.profile_id,
    )

    def resolver(ref: str) -> Path:
        return tmp_path / ref

    return AdapterContext(
        task_key=SimpleNamespace(project_id="project", task_id="task"),  # type: ignore[arg-type]
        agent=agent,
        profile=profile,
        workspace_resolver=resolver,
    )


def test_composition_is_lazy_and_binds_each_adapter_to_task_context(tmp_path: Path) -> None:
    composed = compose_codex_runner(settings(tmp_path))
    assert callable(composed.adapter_factory)
    assert composed.runner_settings.max_unverified_failure_retries == 1
    assert composed.runner_settings.non_provider_errors

    ctx = context(tmp_path)
    adapter = composed.adapter_factory(ctx)
    assert isinstance(adapter, CodexAppServerAdapter)
    assert adapter._settings.workspace_resolver is ctx.workspace_resolver
    assert adapter._settings.scope is not None
    assert adapter._settings.codex_binary == tmp_path / "codex"
    assert adapter._settings.profiles_root == tmp_path / "profiles"


def test_factory_refuses_unsupported_or_changed_profile_credential_reference(
    tmp_path: Path,
) -> None:
    base = context(tmp_path)
    referenced = base.profile.model_copy(
        update={"credential_ref": SecretReference(namespace="secrets", key="codex-profile")}
    )
    referenced_context = AdapterContext(
        task_key=base.task_key,
        agent=base.agent,
        profile=referenced,
        workspace_resolver=base.workspace_resolver,
    )

    with pytest.raises(CodexCompositionRefused, match="credential references are unsupported"):
        _compose_codex_runner(
            settings(tmp_path), profile_lookup=lambda _profile_id: referenced
        ).adapter_factory(referenced_context)

    with pytest.raises(CodexCompositionRefused, match="binding is not current"):
        _compose_codex_runner(
            settings(tmp_path),
            profile_lookup=lambda _profile_id: _profile_lookup("profile.codex").model_copy(
                update={"revision": 2}
            ),
        ).adapter_factory(base)


def test_composition_passes_explicit_process_use_context_to_task_adapter(tmp_path: Path) -> None:
    capsule: RecoveryCapsuleV2 = _make_v2_capsule(tmp_path)
    journal = cast(ProcessUseJournalStore, object())
    configured = CodexRunnerSettings(
        codex_binary=tmp_path / "codex",
        profiles_root=tmp_path / "profiles",
        path="/usr/bin:/bin",
        cli_version="0.166.0",
        scope=ScopeSettings(),
        process_use_capsule=capsule,
        process_use_journal=journal,
    )
    adapter = compose_codex_runner(configured).adapter_factory(context(tmp_path))
    assert isinstance(adapter, CodexAppServerAdapter)
    assert adapter._settings.process_use_capsule is capsule
    assert adapter._settings.process_use_journal is journal


def test_composition_passes_owner_process_use_port_to_task_adapter(tmp_path: Path) -> None:
    capsule = _make_v2_capsule(tmp_path).model_copy(update={"provider_runtime_digest": "a" * 64})
    journal = cast(ProcessUseJournalStore, object())
    owner_port = cast(Any, object())
    configured = CodexRunnerSettings(
        codex_binary=Path(capsule.executables[1].identity.physical.path),
        profiles_root=Path(capsule.profiles_root.path),
        path="/usr/bin:/bin",
        cli_version="0.166.0",
        scope=ScopeSettings(
            systemd_run=Path(capsule.scope.systemd_run),
            systemctl=Path(capsule.scope.systemctl),
            env_binary=Path(capsule.scope.env_binary),
            launcher_path=capsule.scope.launcher_path,
            runtime_dir=Path(capsule.scope.runtime_dir),
            cgroup_root=Path(capsule.scope.cgroup_root),
            command_timeout=capsule.scope.command_timeout,
            stop_timeout=capsule.scope.stop_timeout,
            kill_wait=capsule.scope.kill_wait,
            join_timeout=capsule.scope.join_timeout,
            poll_interval=capsule.scope.poll_interval,
        ),
        process_use_capsule=capsule,
        process_use_journal=journal,
    )
    base = context(tmp_path, role_id="role.codex")
    adapter_context = AdapterContext(
        task_key=base.task_key,
        agent=base.agent,
        profile=base.profile,
        workspace_resolver=base.workspace_resolver,
        snapshot=base.snapshot,
        owner_process_use_port=owner_port,
    )
    adapter = compose_codex_runner(configured).adapter_factory(adapter_context)
    assert isinstance(adapter, CodexAppServerAdapter)
    assert adapter._settings.owner_process_use_port is owner_port


@pytest.mark.asyncio
async def test_composition_passes_explicit_process_use_context_to_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    journal = cast(ProcessUseJournalStore, object())
    configured = CodexRunnerSettings(
        codex_binary=tmp_path / "codex",
        profiles_root=tmp_path / "profiles",
        path="/usr/bin:/bin",
        cli_version="0.166.0",
        scope=ScopeSettings(),
        process_use_capsule=capsule,
        process_use_journal=journal,
    )

    async def observe(settings: Any, _profile_id: str) -> CodexQuotaResult:
        assert settings.process_use_capsule is capsule
        assert settings.process_use_journal is journal
        return CodexQuotaResult(
            observation=QuotaObservation(
                availability="UNKNOWN", observed_at=NOW, billing="UNKNOWN"
            ),
            snapshot=None,
            unknown_reason="OTHER_BUCKET_REACHED",
            cli_version="0.166.0",
            observed_at=NOW,
        )

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", observe)
    composition = compose_codex_runner(configured)
    reading = await composition.observe_quota("profile.codex")
    assert reading.observation.availability == "UNKNOWN"


@pytest.mark.asyncio
async def test_quota_refuses_unsupported_credential_reference_before_observer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def observe(_settings: Any, profile_id: str) -> Any:
        calls.append(profile_id)
        return None

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", observe)
    referenced = _profile_lookup("profile.codex").model_copy(
        update={"credential_ref": SecretReference(namespace="secrets", key="codex-profile")}
    )
    composition = _compose_codex_runner(
        settings(tmp_path), profile_lookup=lambda _profile_id: referenced
    )

    with pytest.raises(CodexCompositionRefused, match="credential references are unsupported"):
        await composition.observe_quota("profile.codex")
    assert calls == []


@pytest.mark.asyncio
async def test_quota_refuses_when_profile_credential_preflight_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[bool] = []

    async def observe(*_args: Any, **_kwargs: Any) -> Any:
        calls.append(True)
        return None

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", observe)
    composition = _compose_codex_runner(settings(tmp_path))

    with pytest.raises(CodexCompositionRefused, match="preflight is unavailable"):
        await composition.observe_quota("profile.codex")
    assert calls == []


@pytest.mark.asyncio
async def test_composition_forwards_exact_owner_quota_identity_and_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    journal = cast(ProcessUseJournalStore, object())
    configured = CodexRunnerSettings(
        codex_binary=tmp_path / "codex",
        profiles_root=tmp_path / "profiles",
        path="/usr/bin:/bin",
        cli_version="0.166.0",
        scope=ScopeSettings(),
        process_use_capsule=capsule,
        process_use_journal=journal,
    )
    owner_port = cast(Any, object())
    seen: list[tuple[Any, str, str, Any]] = []
    expected = CodexQuotaResult(
        observation=QuotaObservation(
            availability="AVAILABLE",
            observed_at=NOW,
            quota_evidence=ProviderObservationEvidence(
                source="READ_ONLY_SNAPSHOT", reference="fixture", observed_at=NOW
            ),
        ),
        snapshot=None,
        unknown_reason=None,
        cli_version="0.166.0",
        observed_at=NOW,
    )

    async def observe(
        quota_settings: Any,
        profile_id: str,
        observation_id: str,
        port: Any,
    ) -> CodexQuotaResult:
        seen.append((quota_settings, profile_id, observation_id, port))
        return expected

    monkeypatch.setattr(runner_module, "observe_codex_quota_owner", observe)
    composition = compose_codex_runner(configured)
    reading = await cast(Any, composition.observe_quota)(
        "profile.codex",
        owner_process_use_port=owner_port,
        owner_process_use_observation_id="quota.observation.exact",
    )
    assert reading.observation == expected.observation
    assert len(seen) == 1
    quota_settings, profile_id, observation_id, port = seen[0]
    assert quota_settings.process_use_capsule is capsule
    assert quota_settings.process_use_journal is journal
    assert (profile_id, observation_id, port) == (
        "profile.codex",
        "quota.observation.exact",
        owner_port,
    )


@pytest.mark.parametrize("missing", ["port", "observation_id"])
@pytest.mark.asyncio
async def test_composition_refuses_partial_owner_quota_context_before_observer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    calls: list[bool] = []

    async def scoped(*_args: Any, **_kwargs: Any) -> Any:
        calls.append(True)
        return None

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    monkeypatch.setattr(runner_module, "observe_codex_quota_owner", scoped)
    composition = compose_codex_runner(settings(tmp_path))
    with pytest.raises(CodexQuotaBoundaryError, match="supplied together"):
        if missing == "port":
            await cast(Any, composition.observe_quota)(
                "profile.codex", owner_process_use_observation_id="quota.observation.partial"
            )
        else:
            await cast(Any, composition.observe_quota)(
                "profile.codex", owner_process_use_port=cast(Any, object())
            )
    assert calls == []


@pytest.mark.parametrize("version", ["0.165.0", "0.166.1", "unknown"])
def test_composition_refuses_versions_outside_live_table(tmp_path: Path, version: str) -> None:
    with pytest.raises(CodexCompositionRefused, match="live-verification table"):
        settings(tmp_path, version=version)


def test_factory_refuses_foreign_provider_lineage(tmp_path: Path) -> None:
    composed = compose_codex_runner(settings(tmp_path))
    with pytest.raises(CodexCompositionRefused, match="Codex lineage"):
        composed.adapter_factory(context(tmp_path, provider="provider.other"))


@pytest.mark.parametrize(
    ("revision", "agent_name"), [(1, "Developer"), (3, "Renamed"), (99, "Fixture")]
)
def test_factory_refuses_reserved_developer_identity_for_every_revision(
    tmp_path: Path, revision: int, agent_name: str
) -> None:
    factory = compose_codex_runner(settings(tmp_path)).adapter_factory
    with pytest.raises(CodexRoleEnforcementUnavailableError) as refused:
        factory(
            context(
                tmp_path, role_id="role.developer", role_revision=revision, agent_name=agent_name
            )
        )
    assert refused.value.code == "ROLE_ENFORCEMENT_UNAVAILABLE"
    assert refused.value.role_id == "role.developer"
    assert refused.value.role_revision == revision
    assert refused.value.profile_id == "profile.codex"
    assert refused.value.contained is True


@pytest.mark.asyncio
async def test_quota_uses_scoped_entry_and_maximum_across_all_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[object, str]] = []
    evidence = ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT", reference="test", observed_at=NOW
    )
    obs = QuotaObservation(
        availability="AVAILABLE",
        observed_at=NOW,
        billing="SUBSCRIPTION_INCLUDED",
        quota_evidence=evidence,
        billing_evidence=evidence,
    )
    snapshot = SimpleNamespace(
        primary=SimpleNamespace(used_percent=11),
        secondary=SimpleNamespace(used_percent=22),
        account_id_sha256="a" * 64,
        buckets=(
            SimpleNamespace(
                primary=SimpleNamespace(used_percent=33),
                secondary=SimpleNamespace(used_percent=94),
            ),
            SimpleNamespace(primary=None, secondary=SimpleNamespace(used_percent=42)),
        ),
    )

    async def scoped(quota_settings: object, profile_id: str) -> Any:
        calls.append((quota_settings, profile_id))
        return SimpleNamespace(cli_version="0.166.0", snapshot=snapshot, observation=obs)

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    composed = compose_codex_runner(settings(tmp_path))
    reading = await composed.observe_quota("profile.codex")
    assert len(calls) == 1 and calls[0][1] == "profile.codex"
    assert getattr(calls[0][0], "scope") is not None
    assert reading.observation == obs
    assert reading.max_used_percent == 94
    assert reading.account_id_sha256 == "a" * 64


@pytest.mark.asyncio
async def test_unverified_quota_version_becomes_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scoped(*args: object) -> Any:
        return SimpleNamespace(
            cli_version="0.167.0",
            snapshot=SimpleNamespace(primary=SimpleNamespace(used_percent=1)),
            observation=QuotaObservation(availability="UNKNOWN", observed_at=NOW),
            observed_at=NOW,
        )

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    reading = await compose_codex_runner(settings(tmp_path)).observe_quota("profile.codex")
    assert reading.observation.availability == "UNKNOWN"
    assert reading.observation.billing == "UNKNOWN"
    assert reading.max_used_percent is None


@pytest.mark.asyncio
async def test_quota_with_no_windows_has_unknown_maximum(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    obs = QuotaObservation(availability="UNKNOWN", observed_at=NOW)

    async def scoped(*args: object) -> Any:
        return SimpleNamespace(
            cli_version="0.166.0",
            snapshot=SimpleNamespace(
                primary=None, secondary=None, buckets=(), account_id_sha256="b" * 64
            ),
            observation=obs,
        )

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    reading = await compose_codex_runner(settings(tmp_path)).observe_quota("profile.codex")
    assert reading.max_used_percent is None
    assert reading.account_id_sha256 == "b" * 64


@pytest.mark.asyncio
async def test_scoped_quota_failure_propagates_as_ineligible_observation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = CodexQuotaError("quota observation unavailable")

    async def scoped(*args: object) -> Any:
        raise error

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    with pytest.raises(CodexQuotaError) as caught:
        await compose_codex_runner(settings(tmp_path)).observe_quota("profile.codex")
    assert caught.value is error


@pytest.mark.asyncio
async def test_process_boundary_acquires_lock_before_inspecting_units(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir(mode=0o700)
    checked: list[bool] = []

    async def list_units(scope: ScopeSettings, profile_id: str) -> tuple[str, ...]:
        contender = launch_module.try_lock_profile(profiles, profile_id)
        checked.append(contender is None)
        if contender is not None:
            contender.release()
        return ()

    monkeypatch.setattr(launch_module, "list_profile_units", list_units)
    composed = compose_codex_runner(settings(tmp_path))
    proof = await composed.process_boundary("profile.codex")
    assert proof.empty is True
    assert checked == [True]
    contender = launch_module.try_lock_profile(profiles, "profile.codex")
    assert isinstance(contender, ProfileLock)
    contender.release()


@pytest.mark.asyncio
async def test_failed_profile_boundary_never_returns_empty_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "profiles").mkdir(mode=0o700)

    async def unavailable(*args: object) -> tuple[str, ...]:
        raise launch_module.LaunchBoundaryUnavailableError("unavailable")

    monkeypatch.setattr(launch_module, "list_profile_units", unavailable)
    proof = await compose_codex_runner(settings(tmp_path)).process_boundary("profile.codex")
    assert proof.empty is False


@pytest.mark.asyncio
async def test_busy_profile_boundary_does_not_touch_units(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def busy_holder(*args: object) -> ProfileHolder:
        return ProfileHolder(units=(), pids=())

    async def forbidden_stop(*args: object) -> bool:
        raise AssertionError("busy profile units must not be stopped")

    monkeypatch.setattr(launch_module, "try_lock_profile", lambda *args: None)
    monkeypatch.setattr(launch_module, "find_profile_holder", busy_holder)
    monkeypatch.setattr(launch_module, "stop_unit_and_prove_empty", forbidden_stop)
    proof = await compose_codex_runner(settings(tmp_path)).process_boundary("profile.codex")
    assert proof.empty is False


@pytest.mark.asyncio
@pytest.mark.parametrize("observed_version", ["0.166.0", "0.167.0"])
async def test_runner_observation_is_recorded_only_for_the_pinned_cli_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, observed_version: str
) -> None:
    profile_dir = tmp_path / "profiles" / "profile.codex"
    profile_dir.mkdir(parents=True)
    result = CodexQuotaResult(
        observation=QuotaObservation(availability="UNKNOWN", observed_at=NOW),
        snapshot=None,
        unknown_reason="AUTH_REQUIRED",
        cli_version=observed_version,
        observed_at=NOW,
    )

    async def scoped(quota_settings: Any, profile_id: str) -> CodexQuotaResult:
        assert profile_id == "profile.codex"
        quota_settings.observation_sink(result)
        return result

    monkeypatch.setattr(runner_module, "observe_codex_quota_scoped", scoped)
    reading = await compose_codex_runner(settings(tmp_path)).observe_quota("profile.codex")
    assert reading.observation.availability == "UNKNOWN"
    stored = profile_dir / "quota-observation.json"
    if observed_version == "0.166.0":
        assert stored.exists() and '"origin":"RUNNER_OBSERVATION"' in stored.read_text("ascii")
    else:
        assert not stored.exists()
