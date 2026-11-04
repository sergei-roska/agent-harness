"""Ports, settings, outcomes and errors of the PRODUCT runner (M2-03d3a).

Pure data and small pure rules; no store or provider is touched here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from agent_harness.contracts import AccountProfile, AgentDefinition
from agent_harness.contracts.execution import TaskState
from agent_harness.contracts.providers import QuotaObservation
from agent_harness.core.task_closure import TaskClosure
from agent_harness.providers.base import ProviderAdapter
from agent_harness.state import TaskKey

TASK_WORKSPACE_REF = "task-workspace"


class ProductRunnerError(Exception):
    """Base class for PRODUCT runner failures."""


class RunnerBusy(ProductRunnerError):
    """Another runner call holds the per-Task runner lock."""


class RunnerRefused(ProductRunnerError):
    """An input or precondition does not permit the call; nothing was dispatched."""


class RunnerConflict(ProductRunnerError):
    """A store compare-and-swap was lost or stored history contradicts the request."""


class RunnerBlocked(ProductRunnerError):
    """A step needs a decision (for example a workspace checkpoint failed); state is unchanged."""


@dataclass(frozen=True)
class QuotaReading:
    """One fresh read-only observation of a profile, as the runner needs it.

    `max_used_percent` is the highest used percentage over the observed windows (None when the
    windows are unknown); the margin rule never treats an unknown value as below the margin.
    `account_id_sha256` identifies the account bucket when the provider reports it.
    """

    observation: QuotaObservation
    max_used_percent: int | None = None
    account_id_sha256: str | None = None


QuotaObserver = Callable[[str], Awaitable[QuotaReading]]
"""Read-only observation of one profile id. For Codex the wiring uses the scoped entry point
`observe_codex_quota_scoped` (never the unscoped one); tests use a fake. A raised exception makes
the profile ineligible for the selection round (fail closed)."""


@dataclass(frozen=True)
class AdapterContext:
    """What an adapter factory receives for one Attempt (one adapter instance per Attempt)."""

    task_key: TaskKey
    agent: AgentDefinition
    profile: AccountProfile
    workspace_resolver: Callable[[str], Path]


AdapterFactory = Callable[[AdapterContext], ProviderAdapter]


@dataclass(frozen=True)
class ProductRunnerSettings:
    """Immutable runner inputs. Limits come from the product catalog, not from here."""

    attempt_timeout_seconds: int = 1800
    required_capability_ids: tuple[str, ...] = ()
    # A window at or above this percent is not "below the margin" (docs: D8, R5).
    usage_margin_percent: int = 90
    # Provider failures retried in one Step while usage-limit signals are not live-verified.
    max_unverified_failure_retries: int = 1
    # Exception types an adapter raises when the Harness-owned boundary failed before any
    # provider exchange (for Codex: CodexNonProviderError). They are recorded as "not started".
    non_provider_errors: tuple[type[Exception], ...] = ()
    task_workspace_ref: str = TASK_WORKSPACE_REF

    def __post_init__(self) -> None:
        if not 1 <= self.attempt_timeout_seconds <= 86400:
            raise ValueError("attempt_timeout_seconds must be 1..86400")
        if not 1 <= self.usage_margin_percent <= 100:
            raise ValueError("usage_margin_percent must be 1..100")
        if self.max_unverified_failure_retries < 0:
            raise ValueError("max_unverified_failure_retries cannot be negative")
        if not all(
            isinstance(item, type) and issubclass(item, Exception)
            for item in self.non_provider_errors
        ):
            raise ValueError("non_provider_errors must be Exception types")


RunnerStatus = Literal[
    "WAITING_FOR_APPROVAL",
    "WAITING_FOR_QUOTA",
    "CLOSED",
    "RECOVERING",
    "RECOVERY_REQUIRED",
]


@dataclass(frozen=True)
class RunnerOutcome:
    """Where one explicit runner call stopped; the stores stay authoritative.

    WAITING_FOR_APPROVAL: the change report is published and the user's review is awaited.
    WAITING_FOR_QUOTA: no Agent was eligible; `reset_hint` is the earliest hint (never proof).
    CLOSED: the Task is terminal (`closure` is set when this call closed it).
    RECOVERING: an Attempt is UNKNOWN; resolving it is restart recovery (d3b) or a reconcile call.
    RECOVERY_REQUIRED: a crash window the runner does not resolve itself (d3b).
    """

    status: RunnerStatus
    task_state: TaskState
    reset_hint: datetime | None = None
    closure: TaskClosure | None = None
    detail: str = ""


@dataclass(frozen=True)
class Selection:
    """The Agent chosen by the quota gate and the observation that made it eligible."""

    agent: AgentDefinition
    reading: QuotaReading


@dataclass(frozen=True)
class NoEligibleAgent:
    """No candidate was eligible; `reset_hint` is the earliest reset hint seen, if any."""

    reset_hint: datetime | None = None
    considered: tuple[str, ...] = field(default=())


def is_eligible(reading: QuotaReading) -> bool:
    """Eligible only when AVAILABLE with SUBSCRIPTION_INCLUDED billing (D8).

    METERED and UNKNOWN billing are ineligible whatever the credit switch says: the in-turn
    credit guard (M2-08b) does not exist yet.
    """
    observation = reading.observation
    return (
        observation.availability == "AVAILABLE" and observation.billing == "SUBSCRIPTION_INCLUDED"
    )


def below_margin(reading: QuotaReading, margin_percent: int) -> bool:
    """True only when a window percentage is known and strictly below the margin."""
    used = reading.max_used_percent
    return used is not None and used < margin_percent


__all__ = [
    "AdapterContext",
    "AdapterFactory",
    "NoEligibleAgent",
    "ProductRunnerError",
    "ProductRunnerSettings",
    "QuotaObserver",
    "QuotaReading",
    "RunnerBlocked",
    "RunnerBusy",
    "RunnerConflict",
    "RunnerOutcome",
    "RunnerRefused",
    "RunnerStatus",
    "Selection",
    "TASK_WORKSPACE_REF",
    "below_margin",
    "is_eligible",
]
