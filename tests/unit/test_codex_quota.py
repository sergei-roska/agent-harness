"""Quota observer behavior against a scriptable fake `codex app-server`."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from scope_support import profile_units_cleanup, requires_user_manager
from test_codex_recovery_capsule import _make_v2_capsule

import agent_harness.providers.codex.launch as launch_module
import agent_harness.providers.codex.quota as quota_module
from agent_harness.providers.codex.client import AppServerClient, ClientLimits, TerminationReport
from agent_harness.providers.codex.launch import ScopeSettings, list_profile_units, try_lock_profile
from agent_harness.providers.codex.profile_home import (
    CodexConfigLayerError,
    CodexLaunchSpec,
    CodexProfileHomeIntegrityError,
    CodexProfileHomeInvalidInput,
    prepare_launch,
)
from agent_harness.providers.codex.quota import (
    CodexQuotaBoundaryError,
    CodexQuotaError,
    CodexQuotaProcessError,
    CodexQuotaProfileBusyError,
    CodexQuotaProtocolError,
    CodexQuotaResult,
    CodexQuotaSettings,
    CodexQuotaUnscopedError,
    observe_codex_quota,
    observe_codex_quota_scoped,
    scoped_quota_settings,
)
from agent_harness.providers.codex.recovery_capsule import RecoveryCapsuleV2
from agent_harness.state.invocations import ProcessUseJournalStore

FAKE = Path(__file__).resolve().parents[1] / "codex_quota_fake_server.py"
NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
FAST = ClientLimits(
    default_call_timeout=2.0,
    handshake_timeout=5.0,
    close_grace=0.3,
    term_wait=0.5,
    kill_wait=3.0,
    exit_drain=0.1,
)
CHATGPT = {"type": "chatgpt", "email": "user@example.com", "planType": "plus",
           "workspaceName": "Secret Team"}  # fmt: skip


def snapshot(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "limitId": "codex",
        "planType": "plus",
        "primary": {"usedPercent": 10, "windowDurationMins": 300, "resetsAt": 1800000000},
        "secondary": {"usedPercent": 20, "windowDurationMins": 10080, "resetsAt": 1800500000},
        "credits": {"hasCredits": False, "unlimited": False, "balance": None},
        "rateLimitReachedType": None,
    }
    base.update(over)
    return base


def body(snap: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "rateLimits": snap if snap is not None else snapshot(),
        "ordinaryUsageAllowed": True,
        "accountId": "acct-123",
    }
    result.update(over)
    return result


class Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.root = tmp_path / "profiles"
        self.root.mkdir()
        self.log = tmp_path / "received.log"
        self.pid_file = tmp_path / "pid"

    def settings(self, scenario: dict[str, Any]) -> CodexQuotaSettings:
        scenario_path = self.tmp / "scenario.json"
        scenario_path.write_text(json.dumps(scenario))
        wrapper = self.tmp / "fake-codex"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"exec {sys.executable} -I {FAKE} --scenario {scenario_path} "
            f"--log {self.log} --pid-file {self.pid_file}\n"
        )
        wrapper.chmod(0o755)
        return CodexQuotaSettings(
            codex_binary=wrapper,
            profiles_root=self.root,
            path="/usr/bin:/bin",
            limits=FAST,
        )

    async def observe(self, scenario: dict[str, Any]) -> CodexQuotaResult:
        return await observe_codex_quota(self.settings(scenario), "p1", clock=lambda: NOW)

    def received(self) -> list[str]:
        lines = [json.loads(x) for x in self.log.read_text().splitlines()]
        return [m["method"] for m in lines]


def alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat[stat.rfind(")") + 2] != "Z"


async def test_available_chatgpt_subscription(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": CHATGPT, "rateLimits": body()})
    obs = result.observation
    assert obs.availability == "AVAILABLE"
    assert obs.billing == "SUBSCRIPTION_INCLUDED"
    assert obs.reset_at is None
    assert obs.observed_at == NOW
    assert obs.quota_evidence is not None
    assert obs.quota_evidence.source == "READ_ONLY_SNAPSHOT"
    assert obs.quota_evidence.reference == "codex app-server account/rateLimits/read 9.9.9"
    assert obs.billing_evidence is not None
    assert result.cli_version == "9.9.9"
    detail = result.snapshot
    assert detail is not None
    assert detail.account_kind == "chatgpt"
    assert detail.plan_type == "plus"
    assert detail.limit_id == "codex"
    assert detail.primary is not None and detail.primary.window_duration_mins == 300
    assert detail.secondary is not None and detail.secondary.resets_at == 1800500000
    assert detail.account_id_sha256 == hashlib.sha256(b"acct-123").hexdigest()
    dump = repr(result)
    assert "user@example.com" not in dump and "Secret Team" not in dump and "acct-123" not in dump


async def test_only_allowed_methods_are_sent(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    await rig.observe({"account": CHATGPT, "rateLimits": body()})
    assert rig.received() == [
        "initialize",
        "initialized",
        "config/read",
        "account/read",
        "account/rateLimits/read",
    ]
    params = [json.loads(x).get("params") for x in rig.log.read_text().splitlines()]
    assert params[3] == {"refreshToken": False}
    assert params[4] == {"supportsLunaReserve": False, "excludeResetCreditDetails": True}


async def test_auth_file_replacement_after_preflight_prevents_quota_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = Rig(tmp_path)
    settings = rig.settings({"account": CHATGPT, "rateLimits": body()})
    original_prepare = prepare_launch

    def prepare_then_add_auth_file(
        root: Path,
        profile_id: str,
        codex_binary: Path,
        **kwargs: Any,
    ) -> CodexLaunchSpec:
        launch = original_prepare(root, profile_id, codex_binary, **kwargs)
        auth_file = launch.layout.codex_home / "auth.json"
        auth_file.write_text("non-secret test marker", encoding="ascii")
        auth_file.chmod(0o600)
        return launch

    monkeypatch.setattr(
        "agent_harness.providers.codex.quota.prepare_launch", prepare_then_add_auth_file
    )
    with pytest.raises(CodexProfileHomeIntegrityError):
        await observe_codex_quota(settings, "p1", clock=lambda: NOW)

    assert not rig.pid_file.exists()
    assert not rig.log.exists()


async def test_exhausted_by_reached_type_uses_latest_full_window_reset(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    snap = snapshot(
        rateLimitReachedType="rate_limit_reached",
        primary={"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1800000000},
        secondary={"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 1800500000},
    )
    result = await rig.observe({"account": CHATGPT, "rateLimits": body(snap)})
    assert result.observation.availability == "EXHAUSTED"
    assert result.observation.reset_at == datetime.fromtimestamp(1800500000, UTC)
    assert result.snapshot is not None
    assert result.snapshot.rate_limit_reached_type == "rate_limit_reached"


async def test_exhausted_by_ordinary_usage_not_allowed(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": CHATGPT, "rateLimits": body(ordinaryUsageAllowed=False)})
    assert result.observation.availability == "EXHAUSTED"
    assert result.observation.reset_at is None  # no window reported at 100 percent


async def test_percent_and_reset_time_never_imply_recovery_or_exhaustion(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    snap = snapshot(primary={"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1})
    result = await rig.observe({"account": CHATGPT, "rateLimits": body(snap)})
    assert result.observation.availability == "AVAILABLE"  # only the backend flag decides
    result = await rig.observe(
        {"account": CHATGPT, "rateLimits": body(snapshot(), ordinaryUsageAllowed=None)}
    )
    assert result.observation.availability == "UNKNOWN"


async def test_unknown_when_fields_missing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe(
        {"account": CHATGPT, "rateLimits": {"rateLimits": {"planType": "plus"}}}
    )
    assert result.observation.availability == "UNKNOWN"
    assert result.unknown_reason == "INCOMPLETE_SNAPSHOT"
    assert result.snapshot is not None and result.snapshot.primary is None
    assert result.observation.quota_evidence is not None


async def test_malformed_rate_limits_is_protocol_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProtocolError):
        await rig.observe({"account": CHATGPT, "rateLimits": {"ordinaryUsageAllowed": True}})


@pytest.mark.parametrize("kind", ["apiKey", "amazonBedrock", "gcp"])
async def test_non_chatgpt_accounts_are_metered_and_skip_rate_limits(
    tmp_path: Path, kind: str
) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": {"type": kind}})
    assert result.observation.billing == "METERED"
    assert result.observation.availability == "UNKNOWN"
    assert result.unknown_reason == "QUOTA_NOT_APPLICABLE"
    assert result.observation.billing_evidence is not None
    assert "account/rateLimits/read" not in rig.received()


async def test_unauthenticated_is_a_result_not_an_exception(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": None, "requiresOpenaiAuth": True})
    assert result.observation.availability == "UNKNOWN"
    assert result.observation.billing == "UNKNOWN"
    assert result.unknown_reason == "AUTH_REQUIRED"
    assert result.snapshot is None
    assert "account/rateLimits/read" not in rig.received()


async def test_no_account_without_auth_requirement(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": None, "requiresOpenaiAuth": False})
    assert result.unknown_reason == "NO_ACCOUNT"


async def test_auth_error_from_rate_limits_maps_to_auth_required(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe(
        {
            "account": CHATGPT,
            "rateLimitsError": {
                "code": -32600,
                "message": "codex account authentication required to read rate limits",
            },
        }
    )
    assert result.unknown_reason == "AUTH_REQUIRED"
    assert result.observation.availability == "UNKNOWN"


async def test_other_rate_limits_error_is_protocol_error_without_message(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProtocolError) as info:
        await rig.observe(
            {"account": CHATGPT, "rateLimitsError": {"code": -32000, "message": "secret-detail"}}
        )
    assert "secret-detail" not in str(info.value)


async def test_unsupported_account_kind(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": {"type": "somethingNew"}})
    assert result.unknown_reason == "UNSUPPORTED_ACCOUNT"
    assert result.observation.billing == "UNKNOWN"


@pytest.mark.parametrize(
    ("snap", "expected"),
    [
        (snapshot(credits={"hasCredits": True, "unlimited": False, "balance": "5"}), "METERED"),
        (snapshot(credits={"hasCredits": False, "unlimited": True}), "METERED"),
        (snapshot(credits=None), "SUBSCRIPTION_INCLUDED"),
        (snapshot(credits={"unlimited": False}), "UNKNOWN"),
        (
            snapshot(
                individualLimit={"limit": "1", "used": "0", "remainingPercent": 100, "resetsAt": 1}
            ),
            "UNKNOWN",
        ),  # fmt: skip
        (snapshot(spendControlReached=True), "UNKNOWN"),
        (snapshot(planType="self_serve_business_usage_based"), "METERED"),
        (snapshot(planType="enterprise_cbp_usage_based"), "METERED"),
        (snapshot(planType=None), "SUBSCRIPTION_INCLUDED"),  # account plan plus remains
        (snapshot(rateLimitReachedType="workspace_member_credits_depleted"), "METERED"),
    ],
)
async def test_billing_classification_fails_closed(
    tmp_path: Path, snap: dict[str, Any], expected: str
) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": CHATGPT, "rateLimits": body(snap)})
    assert result.observation.billing == expected
    assert (result.observation.billing_evidence is None) == (expected == "UNKNOWN")
    if snap.get("credits") is not None and snap["credits"].get("hasCredits") is True:
        assert result.snapshot is not None and result.snapshot.has_credits is True


async def test_unknown_plan_and_no_evidence_is_unknown_billing(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    account = dict(CHATGPT, planType="unknown")
    result = await rig.observe(
        {"account": account, "rateLimits": body(snapshot(planType="unknown"))}
    )
    assert result.observation.billing == "UNKNOWN"


async def test_foreign_config_layer_refuses_observation(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexConfigLayerError):
        await rig.observe({"account": CHATGPT, "rateLimits": body(), "config": False})
    assert "account/read" not in rig.received()


async def test_process_failure_is_typed_and_not_retried(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProcessError) as info:
        await rig.observe({"account": CHATGPT, "rateLimits": body(), "exitOn": "account/read"})
    assert "stderr" not in str(info.value).lower()
    assert rig.received().count("initialize") == 1


async def test_call_timeout_is_process_error_and_child_is_gone(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProcessError):
        await rig.observe(
            {"account": CHATGPT, "rateLimits": body(), "hang": "account/rateLimits/read"}
        )
    assert not alive(int(rig.pid_file.read_text()))


async def test_cancellation_tears_down_the_child(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    settings = rig.settings(
        {"account": CHATGPT, "rateLimits": body(), "hang": "account/rateLimits/read"}
    )
    settings = CodexQuotaSettings(
        settings.codex_binary,
        settings.profiles_root,
        settings.path,
        ClientLimits(default_call_timeout=30.0, close_grace=0.3, term_wait=0.5, kill_wait=3.0),
    )
    task = asyncio.create_task(observe_codex_quota(settings, "p1", clock=lambda: NOW))
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and "account/rateLimits/read" not in (
        rig.received() if rig.log.exists() else []
    ):
        await asyncio.sleep(0.02)
    pid = int(rig.pid_file.read_text())
    assert alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not alive(pid)


async def test_missing_binary_is_rejected_before_any_process(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    settings = CodexQuotaSettings(tmp_path / "nope", rig.root, "/usr/bin:/bin", FAST)
    with pytest.raises(CodexProfileHomeInvalidInput):
        await observe_codex_quota(settings, "p1")
    assert not rig.log.exists()


def other_bucket(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "limitId": "codex_other",
        "planType": "plus",
        "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1800100000},
        "secondary": None,
        "credits": {"hasCredits": False, "unlimited": False},
        "rateLimitReachedType": None,
    }
    base.update(over)
    return base


def with_buckets(buckets: Any, **over: Any) -> dict[str, Any]:
    return body(rateLimitsByLimitId=buckets, **over)


async def test_buckets_without_reached_signal_stay_available_and_are_summarized(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    buckets = {"zeta": other_bucket(limitId="zeta"), "codex": snapshot()}
    result = await rig.observe({"account": CHATGPT, "rateLimits": with_buckets(buckets)})
    assert result.observation.availability == "AVAILABLE"
    assert result.observation.billing == "SUBSCRIPTION_INCLUDED"
    assert result.snapshot is not None
    summary = result.snapshot.buckets
    assert [b.limit_id for b in summary] == ["codex", "zeta"]
    assert summary[0].primary is not None and summary[0].primary.window_duration_mins == 300
    assert summary[1].primary is not None and summary[1].primary.used_percent == 100
    assert all(b.rate_limit_reached_type is None for b in summary)


async def test_reached_signal_only_in_other_bucket_is_unknown_not_available(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    buckets = {
        "codex": snapshot(),
        "codex_other": other_bucket(rateLimitReachedType="rate_limit_reached"),
    }
    result = await rig.observe({"account": CHATGPT, "rateLimits": with_buckets(buckets)})
    assert result.observation.availability == "UNKNOWN"
    assert result.observation.reset_at is None
    assert result.unknown_reason == "OTHER_BUCKET_REACHED"
    assert result.snapshot is not None
    reached = {b.limit_id: b.rate_limit_reached_type for b in result.snapshot.buckets}
    assert reached == {"codex": None, "codex_other": "rate_limit_reached"}
    assert result.observation.quota_evidence is not None


async def test_primary_exhaustion_wins_over_other_bucket_state(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    buckets = {"codex_other": other_bucket(rateLimitReachedType="rate_limit_reached")}
    result = await rig.observe(
        {
            "account": CHATGPT,
            "rateLimits": with_buckets(buckets, ordinaryUsageAllowed=False),
        }
    )
    assert result.observation.availability == "EXHAUSTED"
    assert result.unknown_reason is None


@pytest.mark.parametrize(
    ("bucket", "expected"),
    [
        (other_bucket(credits={"hasCredits": True, "unlimited": False}), "METERED"),
        (other_bucket(credits={"hasCredits": False, "unlimited": True}), "METERED"),
        (other_bucket(planType="enterprise_cbp_usage_based"), "METERED"),
        (other_bucket(spendControlReached=True), "UNKNOWN"),
        (
            other_bucket(
                individualLimit={"limit": "1", "used": "0", "remainingPercent": 1, "resetsAt": 1}
            ),  # fmt: skip
            "UNKNOWN",
        ),
        (other_bucket(credits=None), "SUBSCRIPTION_INCLUDED"),
    ],
)
async def test_credit_or_spend_signal_in_any_bucket_blocks_subscription_billing(
    tmp_path: Path, bucket: dict[str, Any], expected: str
) -> None:
    rig = Rig(tmp_path)
    buckets = {"codex": snapshot(), "codex_other": bucket}
    result = await rig.observe({"account": CHATGPT, "rateLimits": with_buckets(buckets)})
    assert result.observation.billing == expected
    assert result.observation.availability == "AVAILABLE"


async def test_credits_depleted_in_other_bucket_is_metered_and_not_available(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    buckets = {"codex_other": other_bucket(rateLimitReachedType="workspace_owner_credits_depleted")}
    result = await rig.observe({"account": CHATGPT, "rateLimits": with_buckets(buckets)})
    assert result.observation.availability == "UNKNOWN"
    assert result.unknown_reason == "OTHER_BUCKET_REACHED"
    assert result.observation.billing == "METERED"


@pytest.mark.parametrize("buckets", [["not", "a", "map"], {"codex": snapshot(), "bad": "x"}])
async def test_unreadable_bucket_data_is_never_available_or_subscription(
    tmp_path: Path, buckets: Any
) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": CHATGPT, "rateLimits": with_buckets(buckets)})
    assert result.observation.availability == "UNKNOWN"
    assert result.unknown_reason == "INCOMPLETE_SNAPSHOT"
    assert result.observation.billing == "UNKNOWN"


@pytest.mark.parametrize(
    "over",
    [
        {"credits": [1]},
        {"credits": "yes"},
        {"credits": {"hasCredits": False, "unlimited": "true"}},
        {"credits": {"hasCredits": False}},
        {"credits": {"unlimited": False}},
        {"spendControlReached": "true"},
        {"spendControlReached": 1},
        {"individualLimit": "x"},
    ],
)
async def test_malformed_billing_signals_are_unknown_and_never_available(
    tmp_path: Path, over: dict[str, Any]
) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe({"account": CHATGPT, "rateLimits": body(snapshot(**over))})
    assert result.observation.billing == "UNKNOWN"
    assert result.observation.billing_evidence is None
    assert result.observation.availability == "UNKNOWN"
    assert result.unknown_reason == "INCOMPLETE_SNAPSHOT"


@pytest.mark.parametrize(
    "bucket",
    [
        other_bucket(credits={"hasCredits": False, "unlimited": "yes"}),
        other_bucket(credits={"hasCredits": False}),
        other_bucket(credits=[1]),
        other_bucket(spendControlReached="true"),
    ],
)
async def test_malformed_billing_signals_in_a_bucket_are_unknown(
    tmp_path: Path, bucket: dict[str, Any]
) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe(
        {"account": CHATGPT, "rateLimits": with_buckets({"codex_other": bucket})}
    )
    assert result.observation.billing == "UNKNOWN"
    assert result.observation.availability == "UNKNOWN"


@pytest.mark.parametrize(
    "plan",
    ["free", "go", "plus", "pro", "prolite", "promax", "team", "business", "enterprise", "edu"],
)
async def test_allowlisted_plans_are_subscription_included(tmp_path: Path, plan: str) -> None:
    rig = Rig(tmp_path)
    account = dict(CHATGPT, planType=plan)
    result = await rig.observe({"account": account, "rateLimits": body(snapshot(planType=plan))})
    assert result.observation.billing == "SUBSCRIPTION_INCLUDED"


@pytest.mark.parametrize(
    "plan",
    [
        "flex_credits",
        "enterprise_cbp_automation",
        "ent26",
        "sci",
        "edu_plus",
        "self_serve_business_prolite",
        "unknown",
        "usage based",
        "",
        5,
        ["plus"],
    ],
)
@pytest.mark.parametrize("where", ["snapshot", "account", "bucket"])
async def test_plan_outside_allowlist_anywhere_is_unknown_billing(
    tmp_path: Path, plan: Any, where: str
) -> None:
    rig = Rig(tmp_path)
    account = dict(CHATGPT, planType=plan) if where == "account" else CHATGPT
    snap = snapshot(planType=plan) if where == "snapshot" else snapshot()
    buckets = (
        {"codex_other": other_bucket(planType=plan, primary=None)} if where == "bucket" else None
    )
    result = await rig.observe(
        {"account": account, "rateLimits": body(snap, rateLimitsByLimitId=buckets)}
    )
    assert result.observation.billing == "UNKNOWN"
    assert result.observation.billing_evidence is None


async def test_usage_based_plan_wins_over_other_unknown_signals(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    result = await rig.observe(
        {
            "account": CHATGPT,
            "rateLimits": body(snapshot(planType="enterprise_cbp_usage_based", credits=[1])),
        }
    )
    assert result.observation.billing == "METERED"


async def test_naive_clock_is_a_typed_error(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaError):
        await observe_codex_quota(
            rig.settings({"account": CHATGPT, "rateLimits": body()}),
            "p1",
            clock=lambda: datetime(2026, 11, 3, 12, 0),
        )


async def test_provider_error_text_is_not_chained(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProtocolError) as info:
        await rig.observe(
            {"account": CHATGPT, "rateLimitsError": {"code": -32000, "message": "secret-detail"}}
        )
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


async def test_unverified_containment_is_reported_even_after_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AppServerClient.close

    async def close_unverified(
        self: AppServerClient[TerminationReport],
    ) -> TerminationReport:
        report = await original(self)
        return TerminationReport(report.exit_code, False, False, False)

    monkeypatch.setattr(AppServerClient, "close", close_unverified)
    rig = Rig(tmp_path)
    with pytest.raises(CodexQuotaProcessError, match="containment") as info:
        await rig.observe({"account": CHATGPT, "rateLimitsError": {"code": -32000, "message": "x"}})
    assert isinstance(info.value.__cause__, CodexQuotaProtocolError)
    with pytest.raises(CodexQuotaProcessError, match="containment"):
        await rig.observe({"account": CHATGPT, "rateLimits": body()})


# ---- profile lock and scope (opt-in through CodexQuotaSettings.scope) ----------------------


@pytest.fixture
def profile() -> Iterator[str]:
    yield from profile_units_cleanup()


def scoped_settings(rig: Rig, scenario: dict[str, Any], **over: Any) -> CodexQuotaSettings:
    base = rig.settings(scenario)
    return CodexQuotaSettings(
        base.codex_binary,
        base.profiles_root,
        base.path,
        over.pop("limits", base.limits),
        scope=over.pop("scope", ScopeSettings()),
    )


@requires_user_manager
async def test_scoped_observation_runs_under_the_lock_in_a_scope(
    tmp_path: Path, profile: str
) -> None:
    rig = Rig(tmp_path)
    settings = scoped_settings(rig, {"account": CHATGPT, "rateLimits": body()})
    result = await observe_codex_quota(settings, profile, clock=lambda: NOW)
    assert result.observation.availability == "AVAILABLE"
    assert rig.received()[:3] == ["initialize", "initialized", "config/read"]
    assert not alive(int(rig.pid_file.read_text()))
    lock = try_lock_profile(rig.root, profile)  # released after the observation
    assert lock is not None
    lock.release()


@requires_user_manager
async def test_busy_profile_is_not_observed_and_its_config_is_not_regenerated(
    tmp_path: Path, profile: str
) -> None:
    rig = Rig(tmp_path)
    holder = try_lock_profile(rig.root, profile)
    assert holder is not None
    settings = scoped_settings(rig, {"account": CHATGPT, "rateLimits": body()})
    with pytest.raises(CodexQuotaProfileBusyError) as info:
        await observe_codex_quota(settings, profile, clock=lambda: NOW)
    assert info.value.profile_id == profile
    assert not rig.log.exists()  # no app-server was started
    assert not (rig.root / profile / "codex" / "config.toml").exists()
    holder.release()
    await observe_codex_quota(settings, profile, clock=lambda: NOW)  # free again


async def test_unavailable_boundary_is_distinct_and_releases_the_lock(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    scope = ScopeSettings(runtime_dir=tmp_path / "no-runtime-dir")
    settings = scoped_settings(rig, {"account": CHATGPT, "rateLimits": body()}, scope=scope)
    with pytest.raises(CodexQuotaBoundaryError) as info:
        await observe_codex_quota(settings, "p1", clock=lambda: NOW)
    assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    assert isinstance(info.value, CodexQuotaProcessError)
    assert not rig.log.exists()
    lock = try_lock_profile(rig.root, "p1")
    assert lock is not None
    lock.release()


@requires_user_manager
async def test_scoped_cancellation_empties_the_scope_and_releases_the_lock(
    tmp_path: Path, profile: str
) -> None:
    rig = Rig(tmp_path)
    limits = ClientLimits(default_call_timeout=30.0, close_grace=0.3, term_wait=0.5, kill_wait=3.0)
    settings = scoped_settings(
        rig,
        {"account": CHATGPT, "rateLimits": body(), "hang": "account/rateLimits/read"},
        limits=limits,
    )
    task = asyncio.create_task(observe_codex_quota(settings, profile, clock=lambda: NOW))
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and "account/rateLimits/read" not in (
        rig.received() if rig.log.exists() else []
    ):
        await asyncio.sleep(0.02)
    pid = int(rig.pid_file.read_text())
    assert alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not alive(pid)
    lock = try_lock_profile(rig.root, profile)
    assert lock is not None
    lock.release()
    assert await list_profile_units(ScopeSettings(), profile) == ()


@requires_user_manager
async def test_scoped_unverified_containment_keeps_the_boundary_code(
    tmp_path: Path, profile: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AppServerClient.close

    async def close_unverified(
        self: AppServerClient[TerminationReport],
    ) -> TerminationReport:
        report = await original(self)
        return TerminationReport(report.exit_code, False, False, False, report.scope_unit)

    monkeypatch.setattr(AppServerClient, "close", close_unverified)
    rig = Rig(tmp_path)
    settings = scoped_settings(rig, {"account": CHATGPT, "rateLimits": body()})
    with pytest.raises(CodexQuotaBoundaryError, match="containment") as info:
        await observe_codex_quota(settings, profile, clock=lambda: NOW)
    assert info.value.code == "LAUNCH_BOUNDARY_UNAVAILABLE"
    lock = try_lock_profile(rig.root, profile)
    assert lock is not None
    lock.release()


# ---- live entry point: scope is not optional -----------------------------------------------


def test_scoped_quota_settings_always_carry_a_scope(tmp_path: Path) -> None:
    default = scoped_quota_settings(Path("/bin/true"), tmp_path, "/usr/bin:/bin")
    assert isinstance(default.scope, ScopeSettings)
    custom = ScopeSettings(join_timeout=3.0)
    assert scoped_quota_settings(Path("/bin/true"), tmp_path, "/bin", scope=custom).scope is custom
    limits = ClientLimits(default_call_timeout=1.0)
    assert (
        scoped_quota_settings(Path("/bin/true"), tmp_path, "/bin", limits=limits).limits is limits
    )


def test_scoped_quota_settings_pass_process_use_context(tmp_path: Path) -> None:
    capsule: RecoveryCapsuleV2 = _make_v2_capsule(tmp_path)
    journal = cast(ProcessUseJournalStore, object())
    settings = scoped_quota_settings(
        Path("/bin/true"),
        tmp_path,
        "/usr/bin:/bin",
        process_use_capsule=capsule,
        process_use_journal=journal,
    )
    assert settings.process_use_capsule is capsule
    assert settings.process_use_journal is journal
    with pytest.raises(ValueError, match="configured together"):
        scoped_quota_settings(
            Path("/bin/true"),
            tmp_path,
            "/usr/bin:/bin",
            process_use_capsule=capsule,
        )
    with pytest.raises(ValueError, match="requires scope settings"):
        CodexQuotaSettings(
            Path("/bin/true"),
            tmp_path,
            "/usr/bin:/bin",
            scope=None,
            process_use_capsule=capsule,
            process_use_journal=journal,
        )


async def test_journal_quota_acquisition_skips_legacy_prefix_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capsule = _make_v2_capsule(tmp_path)
    journal = cast(ProcessUseJournalStore, object())
    root = tmp_path / "profiles"
    root.mkdir(exist_ok=True)
    settings = CodexQuotaSettings(
        Path("/bin/true"),
        root,
        "/usr/bin:/bin",
        scope=ScopeSettings(),
        process_use_capsule=capsule,
        process_use_journal=journal,
    )

    async def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("journal-enabled acquisition must not use legacy unit cleanup")

    async def observe_locked(
        _settings: CodexQuotaSettings,
        _profile_id: str,
        _clock: Any,
        lock: Any,
    ) -> CodexQuotaResult:
        assert lock is not None and lock.held
        return cast(CodexQuotaResult, object())

    monkeypatch.setattr(quota_module, "acquire_profile", forbidden)
    monkeypatch.setattr(launch_module, "list_profile_units", forbidden)
    monkeypatch.setattr(launch_module, "stop_unit_and_prove_empty", forbidden)
    monkeypatch.setattr(quota_module, "_observe_locked", observe_locked)
    result = await observe_codex_quota(settings, "profile.fixture")
    assert result is not None
    lock = try_lock_profile(root, "profile.fixture")
    assert lock is not None
    lock.release()


async def test_quota_observer_defensively_rejects_unscoped_journal_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = object.__new__(CodexQuotaSettings)
    object.__setattr__(settings, "codex_binary", Path("/bin/true"))
    object.__setattr__(settings, "profiles_root", tmp_path)
    object.__setattr__(settings, "path", "/usr/bin:/bin")
    object.__setattr__(settings, "scope", None)
    object.__setattr__(settings, "process_use_capsule", None)
    object.__setattr__(settings, "process_use_journal", cast(ProcessUseJournalStore, object()))

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        pytest.fail("unscoped journal settings must be refused before acquisition")

    monkeypatch.setattr(quota_module, "acquire_profile_lock_only", forbidden)
    with pytest.raises(CodexQuotaUnscopedError, match="requires scope settings"):
        await observe_codex_quota(settings, "profile.fixture")


async def test_scoped_entry_point_refuses_unscoped_settings_before_touching_anything(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    unscoped = rig.settings({"account": CHATGPT, "rateLimits": body()})
    assert unscoped.scope is None
    with pytest.raises(CodexQuotaUnscopedError):
        await observe_codex_quota_scoped(unscoped, "p1", clock=lambda: NOW)
    assert not rig.log.exists()  # no app-server was started
    assert not (rig.root / "p1").exists()  # no profile home or lock file was created
    assert isinstance(CodexQuotaUnscopedError("x"), CodexQuotaError)
    assert not isinstance(CodexQuotaUnscopedError("x"), CodexQuotaProcessError)


@requires_user_manager
async def test_scoped_entry_point_observes_in_a_scope(tmp_path: Path, profile: str) -> None:
    rig = Rig(tmp_path)
    base = rig.settings({"account": CHATGPT, "rateLimits": body()})
    settings = scoped_quota_settings(base.codex_binary, base.profiles_root, base.path, limits=FAST)
    result = await observe_codex_quota_scoped(settings, profile, clock=lambda: NOW)
    assert result.observation.availability == "AVAILABLE"
    assert not alive(int(rig.pid_file.read_text()))
    lock = try_lock_profile(rig.root, profile)
    assert lock is not None
    lock.release()
    assert await list_profile_units(ScopeSettings(), profile) == ()
