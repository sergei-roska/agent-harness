"""Read-only Codex profile status endpoint: states and redaction (no provider call)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from codex_credential_support import AUTH_MARKER, seed_eligible
from product_catalog_fixtures import profile as catalog_profile
from test_product_task_submission_api import make_app, make_service, request

from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.control_plane.codex_quota_observation import (
    QuotaObservationRecord,
    freshness,
    read_quota_observation,
    record_runner_observation,
    write_quota_observation,
)
from agent_harness.providers.codex.credential_store import CodexCredentialStore
from agent_harness.providers.codex.profile_home import prepare_profile_home
from agent_harness.providers.codex.quota import (
    CodexQuotaResult,
    CodexQuotaSnapshot,
    CodexQuotaWindow,
)

CODEX = "provider.codex"
SECRET = "SYNTHETIC-SECRET-MARKER-9137"


class _Catalog:
    def __init__(self, items: list[Any]) -> None:
        self._items = tuple(items)

    def list_profiles(self) -> tuple[Any, ...]:
        return self._items


def _profile(root: Path, profile_id: str, provider: str = CODEX) -> Any:
    item = catalog_profile(profile_id, provider_id=provider)
    return item.model_copy(update={"profiles_root_ref": str(root)})


def test_codex_profiles_report_states_and_never_expose_secret_bytes(tmp_path: Path) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.ready")
    absent = prepare_profile_home(root, "profile.absent")
    CodexCredentialStore.initialize(absent.profile_dir, "profile.absent")
    (absent.codex_home / "auth.json").write_text(SECRET, encoding="ascii")
    items = [
        _profile(root, "profile.ready"),
        _profile(root, "profile.absent"),
        _profile(root, "profile.norecord"),
        _profile(root, "profile.fake", provider="provider.fake"),
    ]
    service, resources, _ = make_service()
    resources.catalog = _Catalog(items)  # type: ignore[assignment]
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )

    response = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    text = json.dumps(response.json())
    assert SECRET not in text and AUTH_MARKER not in text
    body = response.json()
    assert body["state"] == "AVAILABLE"
    by_id = {entry["profile_id"]: entry for entry in body["profiles"]}
    assert set(by_id) == {"profile.ready", "profile.absent", "profile.norecord"}
    assert by_id["profile.ready"]["credential"]["state"] == "ELIGIBLE"
    assert by_id["profile.ready"]["credential"]["reason_code"] == "AUTH_VERIFIED"
    assert by_id["profile.absent"]["credential"]["state"] == "ABSENT"
    assert by_id["profile.norecord"]["credential"]["state"] is None
    assert by_id["profile.norecord"]["credential"]["reason_code"] == "RECORD_MISSING"
    ready = by_id["profile.ready"]
    assert ready["quota"]["status"] == "UNKNOWN" and ready["quota"]["freshness"] == "UNKNOWN"
    assert ready["billing_class"] == "UNKNOWN"
    assert ready["credit_use"]["control"] == "DISABLED" and ready["credit_use"]["allowed"] is False
    assert body["commands"]["verify"].endswith(f"--profiles-root {root}")


def test_codex_profiles_without_provider_runtime_are_explicitly_unavailable() -> None:
    service, resources, _ = make_service()
    resources.catalog = _Catalog([])  # type: ignore[assignment]

    response = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "NOT_CONFIGURED" and body["profiles"] == []
    assert "<profiles-root>" in body["commands"]["observe"]


def test_quota_freshness_is_computed_from_observed_at_at_the_window_edges() -> None:
    now = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    assert freshness(None, now) == "UNKNOWN"
    assert freshness(now - timedelta(minutes=15), now) == "FRESH"
    assert freshness(now - timedelta(minutes=15, seconds=1), now) == "STALE"
    assert freshness(now + timedelta(seconds=1), now) == "UNKNOWN"


def test_stored_observation_is_reported_stale_and_corrupt_records_are_not_inferred(
    tmp_path: Path,
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.stale")
    seed_eligible(root, "profile.bad")
    old = datetime.now(UTC) - timedelta(hours=1)
    write_quota_observation(
        root / "profile.stale",
        QuotaObservationRecord(
            schema_version=1,
            observed_at=old,
            origin="CHECK_LOGIN",
            source="READ_ONLY_SNAPSHOT",
            availability="EXHAUSTED",
            billing="SUBSCRIPTION_INCLUDED",
            reset_at=None,
        ),
    )
    (root / "profile.bad" / "quota-observation.json").write_text("{not json", encoding="ascii")
    service, resources, _ = make_service()
    resources.catalog = _Catalog(  # type: ignore[assignment]
        [_profile(root, "profile.stale"), _profile(root, "profile.bad")]
    )
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )

    body = request(make_app(service), "GET", "/api/v1/product/codex/profiles").json()

    by_id = {entry["profile_id"]: entry for entry in body["profiles"]}
    stale = by_id["profile.stale"]
    assert stale["quota"]["status"] == "OBSERVED" and stale["quota"]["availability"] == "EXHAUSTED"
    assert stale["quota"]["freshness"] == "STALE"
    assert stale["billing_class"] == "SUBSCRIPTION_INCLUDED"
    bad = by_id["profile.bad"]
    assert bad["quota"]["status"] == "UNKNOWN" and bad["quota"]["reason_code"] == "RECORD_CORRUPT"
    assert bad["quota"]["freshness"] == "UNKNOWN" and bad["billing_class"] == "UNKNOWN"


def test_profiles_sharing_an_account_bucket_name_each_other_without_the_hash(
    tmp_path: Path,
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    shared_hash = "cd" * 32
    items = []
    for profile_id in ("profile.a", "profile.b", "profile.solo"):
        seed_eligible(root, profile_id)
        item = _profile(root, profile_id)
        if profile_id != "profile.solo":
            item = item.model_copy(update={"account_id_sha256": shared_hash})
        items.append(item)
    service, resources, _ = make_service()
    resources.catalog = _Catalog(items)  # type: ignore[assignment]
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )

    response = request(make_app(service), "GET", "/api/v1/product/codex/profiles")

    assert shared_hash not in json.dumps(response.json())
    by_id = {entry["profile_id"]: entry for entry in response.json()["profiles"]}
    assert by_id["profile.a"]["account_bucket"] == {
        "shared": True,
        "shared_with_profile_ids": ["profile.b"],
    }
    assert by_id["profile.b"]["account_bucket"]["shared_with_profile_ids"] == ["profile.a"]
    assert by_id["profile.solo"]["account_bucket"] == {
        "shared": False,
        "shared_with_profile_ids": [],
    }


def test_runner_observation_is_stored_with_its_origin_and_no_account_identifier(
    tmp_path: Path,
) -> None:
    root = tmp_path / "profiles"
    root.mkdir(mode=0o700)
    seed_eligible(root, "profile.runner")
    observed = datetime.now(UTC) - timedelta(minutes=1)
    account_hash = "9" * 64
    evidence = ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT",
        reference="codex app-server account/rateLimits/read 0.166.0",
        observed_at=observed,
    )
    result = CodexQuotaResult(
        observation=QuotaObservation(
            availability="AVAILABLE",
            billing="SUBSCRIPTION_INCLUDED",
            observed_at=observed,
            quota_evidence=evidence,
            billing_evidence=evidence,
        ),
        snapshot=CodexQuotaSnapshot(
            account_kind="chatgpt",
            plan_type="plus",
            limit_id="codex",
            primary=CodexQuotaWindow(used_percent=40, window_duration_mins=300, resets_at=None),
            secondary=None,
            rate_limit_reached_type=None,
            ordinary_usage_allowed=True,
            has_credits=False,
            credits_unlimited=False,
            spend_control_reached=False,
            account_id_sha256=account_hash,
        ),
        unknown_reason=None,
        cli_version="0.166.0",
        observed_at=observed,
    )
    assert record_runner_observation(root / "profile.runner", result) is True
    raw = (root / "profile.runner" / "quota-observation.json").read_text(encoding="ascii")
    assert account_hash not in raw and "plus" not in raw
    stored = read_quota_observation(root / "profile.runner")
    assert stored is not None
    assert (stored.origin, stored.availability, stored.billing) == (
        "RUNNER_OBSERVATION",
        "AVAILABLE",
        "SUBSCRIPTION_INCLUDED",
    )
    assert stored.primary is not None and stored.primary.used_percent == 40
    service, resources, _ = make_service()
    resources.catalog = _Catalog(  # type: ignore[assignment]
        [_profile(root, "profile.runner")]
    )
    resources.provider_runtime_observation = SimpleNamespace(  # type: ignore[attr-defined]
        settings=SimpleNamespace(profiles_root=root, codex_binary=Path("/pinned/codex"))
    )
    body = request(make_app(service), "GET", "/api/v1/product/codex/profiles").json()
    quota = body["profiles"][0]["quota"]
    assert quota["status"] == "OBSERVED" and quota["origin"] == "RUNNER_OBSERVATION"
    # A failed write only reports that nothing was recorded; it never raises.
    assert record_runner_observation(tmp_path / "missing", result) is False
