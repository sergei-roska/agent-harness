"""Pure fail-closed admission checks for subscription-only Codex turns."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent_harness.providers.codex.quota import (
    CodexQuotaResult,
    classify_codex_billing_snapshot,
    map_codex_rate_limits,
)

SPENDING_MARGIN_PERCENT = 90
_EXHAUSTED_REACHED_TYPES = frozenset(
    {
        "rate_limit_reached",
        "workspace_owner_usage_limit_reached",
        "workspace_member_usage_limit_reached",
    }
)


@dataclass(frozen=True)
class SpendingAssessment:
    allowed: bool
    exhausted: bool = False


def _window_percentages(snapshot: Mapping[str, Any]) -> tuple[tuple[int, ...], bool]:
    percentages: list[int] = []
    malformed = False
    for name in ("primary", "secondary"):
        if name not in snapshot or snapshot[name] is None:
            continue
        window = snapshot[name]
        if not isinstance(window, Mapping):
            malformed = True
            continue
        used = window.get("usedPercent")
        if isinstance(used, bool) or not isinstance(used, int) or not 0 <= used <= 100:
            malformed = True
            continue
        duration = window.get("windowDurationMins")
        if duration is not None and (
            isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0
        ):
            malformed = True
        reset = window.get("resetsAt")
        if reset is not None and (
            isinstance(reset, bool) or not isinstance(reset, int) or reset < 0
        ):
            malformed = True
        percentages.append(used)
    return tuple(percentages), malformed


def _read_snapshots(body: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...] | None:
    top = body.get("rateLimits")
    if not isinstance(top, Mapping):
        return None
    snapshots: list[Mapping[str, Any]] = [top]
    raw_buckets = body.get("rateLimitsByLimitId")
    if raw_buckets is None:
        return tuple(snapshots)
    if not isinstance(raw_buckets, Mapping):
        return None
    for value in raw_buckets.values():
        if not isinstance(value, Mapping):
            return None
        snapshots.append(value)
    return tuple(snapshots)


def _all_percentages(snapshots: tuple[Mapping[str, Any], ...]) -> tuple[tuple[int, ...], bool]:
    percentages: list[int] = []
    malformed = False
    for snapshot in snapshots:
        values, bad = _window_percentages(snapshot)
        percentages.extend(values)
        malformed = malformed or bad
    return tuple(percentages), malformed


def assess_rate_limits_read(
    account: Mapping[str, Any],
    response: object,
    *,
    cli_version: str,
    observed_at: datetime,
) -> tuple[CodexQuotaResult, SpendingAssessment]:
    """Map a full fresh read and enforce the subscription-only admission margin."""
    mapped = map_codex_rate_limits(
        account, response, cli_version=cli_version, observed_at=observed_at
    )
    body = response if isinstance(response, Mapping) else None
    snapshots = _read_snapshots(body) if body is not None else None
    if snapshots is None:
        return mapped, SpendingAssessment(False)
    percentages, malformed_windows = _all_percentages(snapshots)
    plans = (account.get("planType"), *(item.get("planType") for item in snapshots))
    billing = classify_codex_billing_snapshot(
        plans,
        snapshots,
    )
    ordinary = body.get("ordinaryUsageAllowed")
    reached = any(item.get("rateLimitReachedType") is not None for item in snapshots)
    safe = (
        ordinary is True
        and mapped.observation.availability == "AVAILABLE"
        and billing == "SUBSCRIPTION_INCLUDED"
        and bool(percentages)
        and not malformed_windows
        and not reached
        and all(value < SPENDING_MARGIN_PERCENT for value in percentages)
    )
    return mapped, SpendingAssessment(
        allowed=safe,
        exhausted=(
            body.get("ordinaryUsageAllowed") is False
            or (
                isinstance(snapshots[0].get("rateLimitReachedType"), str)
                and snapshots[0].get("rateLimitReachedType") in _EXHAUSTED_REACHED_TYPES
            )
        ),
    )


def assess_rate_limits_update(value: object) -> SpendingAssessment:
    """Assess a rolling notification without inventing read-only fields or cached context."""
    if not isinstance(value, Mapping):
        return SpendingAssessment(False)
    snapshots = (value,)
    percentages, malformed_windows = _all_percentages(snapshots)
    plan = value.get("planType")
    billing = classify_codex_billing_snapshot((plan,), snapshots)
    reached = value.get("rateLimitReachedType")
    exhausted = isinstance(reached, str) and reached in _EXHAUSTED_REACHED_TYPES
    safe = (
        billing == "SUBSCRIPTION_INCLUDED"
        and bool(percentages)
        and not malformed_windows
        and reached is None
        and all(value < SPENDING_MARGIN_PERCENT for value in percentages)
    )
    return SpendingAssessment(allowed=safe, exhausted=exhausted)
