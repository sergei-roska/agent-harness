"""Pure admission rules for Codex full quota reads and rolling updates."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from agent_harness.providers.codex.spending import (
    assess_rate_limits_read,
    assess_rate_limits_update,
)

NOW = datetime(2026, 11, 4, tzinfo=UTC)
ACCOUNT = {"type": "chatgpt", "planType": "plus"}


def rate_limits(**overrides: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "rateLimits": {
            "planType": "plus",
            "limitId": "codex",
            "primary": {"usedPercent": 10, "windowDurationMins": 300},
            "secondary": {"usedPercent": 20, "windowDurationMins": 10080},
            "rateLimitReachedType": None,
            "credits": {"hasCredits": False, "unlimited": False},
            "spendControlReached": False,
        },
        "ordinaryUsageAllowed": True,
    }
    value.update(overrides)
    return value


def evaluate(raw: object) -> tuple[Any, Any]:
    return assess_rate_limits_read(ACCOUNT, raw, cli_version="0.166.0", observed_at=NOW)


def test_full_subscription_snapshot_and_empty_bucket_map_are_admitted() -> None:
    mapped, assessment = evaluate(rate_limits(rateLimitsByLimitId={}))
    assert assessment.allowed is True
    assert mapped.observation.billing == "SUBSCRIPTION_INCLUDED"


@pytest.mark.parametrize(
    "raw",
    [
        rate_limits(ordinaryUsageAllowed=False),
        rate_limits(rateLimits={**rate_limits()["rateLimits"], "planType": "usage_based"}),
        rate_limits(
            rateLimits={
                **rate_limits()["rateLimits"],
                "credits": {"hasCredits": True, "unlimited": False},
            }
        ),
        rate_limits(
            rateLimits={
                **rate_limits()["rateLimits"],
                "secondary": {"usedPercent": 90, "windowDurationMins": 10080},
            }
        ),
        rate_limits(rateLimits={**rate_limits()["rateLimits"], "secondary": {"usedPercent": "20"}}),
        rate_limits(
            rateLimitsByLimitId={
                "other": {
                    "planType": "plus",
                    "primary": {"usedPercent": 12},
                    "secondary": {"usedPercent": False},
                }
            }
        ),
    ],
)
def test_full_snapshot_denies_unknown_metered_exhausted_and_malformed_data(raw: object) -> None:
    _, assessment = evaluate(raw)
    assert assessment.allowed is False


def test_read_quota_exhaustion_requires_explicit_known_evidence() -> None:
    _, explicit = evaluate(
        rate_limits(
            rateLimits={**rate_limits()["rateLimits"], "rateLimitReachedType": "rate_limit_reached"}
        )
    )
    _, malformed = evaluate(
        rate_limits(
            rateLimits={**rate_limits()["rateLimits"], "rateLimitReachedType": {"bad": True}}
        )
    )
    assert explicit.exhausted is True
    assert malformed.exhausted is False


def test_usage_limit_reached_notification_is_quota_but_credit_depletion_is_not() -> None:
    base = {"planType": "plus", "primary": {"usedPercent": 10}}
    usage = assess_rate_limits_update(
        {**base, "rateLimitReachedType": "workspace_member_usage_limit_reached"}
    )
    credits = assess_rate_limits_update(
        {**base, "rateLimitReachedType": "workspace_member_credits_depleted"}
    )
    assert usage.allowed is False and usage.exhausted is True
    assert credits.allowed is False and credits.exhausted is False


def test_sparse_notification_without_subscription_and_windows_stops() -> None:
    assert assess_rate_limits_update({"limitId": "codex"}).allowed is False
    assert (
        assess_rate_limits_update({"planType": "plus", "primary": {"usedPercent": 10}}).allowed
        is True
    )


def test_notification_does_not_require_ordinary_usage_allowed_or_filter_limit_id() -> None:
    notification = {
        "limitId": "future_bucket",
        "planType": "plus",
        "primary": {"usedPercent": 10},
        "secondary": {"usedPercent": 20},
        "rateLimitReachedType": None,
        "credits": {"hasCredits": False, "unlimited": False},
        "spendControlReached": False,
    }
    assert "ordinaryUsageAllowed" not in notification
    assert assess_rate_limits_update(notification).allowed is True


@pytest.mark.parametrize(
    "notification",
    [
        {"planType": "plus", "primary": {"usedPercent": 100}, "rateLimitReachedType": None},
        {
            "planType": "plus",
            "primary": {"usedPercent": 10},
            "rateLimitReachedType": "rate_limit_reached",
        },
        {
            "planType": "plus",
            "primary": {"usedPercent": 10},
            "credits": {"hasCredits": True, "unlimited": False},
        },
        {"planType": "plus", "primary": {"usedPercent": 10}, "secondary": "malformed"},
    ],
)
def test_unsafe_notification_stops(notification: dict[str, Any]) -> None:
    assert assess_rate_limits_update(notification).allowed is False


def test_unknown_reached_notification_stops_without_claiming_exhaustion() -> None:
    assessment = assess_rate_limits_update(
        {
            "planType": "plus",
            "primary": {"usedPercent": 10},
            "rateLimitReachedType": "future_signal",
        }
    )
    assert assessment.allowed is False
    assert assessment.exhausted is False
