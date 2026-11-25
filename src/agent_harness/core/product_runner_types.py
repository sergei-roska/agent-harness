"""Ports, settings, outcomes and errors of the PRODUCT runner (M2-03d3a).

Pure data and small pure rules; no store or provider is touched here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from agent_harness.contracts import AccountProfile, AgentDefinition, ConfigurationSnapshot
from agent_harness.contracts.execution import TaskState
from agent_harness.contracts.providers import QuotaObservation
from agent_harness.core.task_closure import TaskClosure
from agent_harness.providers.base import ProviderAdapter
from agent_harness.state import TaskKey
from agent_harness.state.invocations import ProviderInvocationKey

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


class ProductProcessUseGatePort(Protocol):
    """Generation lease port used only around one ProductRunner owner-task visit."""

    @property
    def generation(self) -> str: ...

    async def acquire_if_open(self, generation: str) -> object | None: ...

    def release(self, lease: object) -> None: ...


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
    snapshot: ConfigurationSnapshot | None = None
    owner_process_use_port: ProductOwnerRequestPort | None = None


class ProductOwnerRequestPort(Protocol):
    """Provider-neutral request/reply facade supplied to an owner-mediated adapter."""

    async def request_launch(self, request: object, *, lock_source: object) -> object: ...

    async def request_resolution(self, request: object, *, session_join: object) -> object: ...


AdapterFactory = Callable[[AdapterContext], ProviderAdapter]
"""Construct one adapter without starting a provider process or submitting work."""

CandidateAdmission = Callable[[ConfigurationSnapshot, AgentDefinition, AccountProfile], None]
"""Refuse a candidate Agent by raising, before any quota observation is requested."""


@dataclass(frozen=True)
class BoundaryProof:
    """Result of the process-boundary check of one profile after a crash.

    `empty` is True only when the profile's leftover units were stopped and proven empty while
    the profile lock was held. Anything else (a busy lock, a unit that would not stop, an
    unavailable launcher) is `empty=False`; the runner then writes nothing and stays put.
    """

    empty: bool
    detail: str = ""


ProcessBoundary = Callable[[str], Awaitable[BoundaryProof]]
"""Restart boundary of one profile id. For Codex the wiring acquires the profile lock first, then
stops every leftover unit of that profile and confirms its cgroups are empty (M2-03b order, D5);
tests use a fake. A raised exception counts as "not proven" (fail closed). Without this port the
runner never reconciles an interrupted Attempt by itself."""


@dataclass(frozen=True)
class ProcessBoundaryContext:
    """Trusted Product owner identity used when requesting a typed Attempt proof."""

    runtime_id: str
    owner_generation: int
    capsule_digest: str

    def __post_init__(self) -> None:
        if (
            not self.runtime_id
            or type(self.owner_generation) is not int
            or self.owner_generation < 1
        ):
            raise ValueError("typed process-boundary owner identity is invalid")
        if len(self.capsule_digest) != 64 or any(
            character not in "0123456789abcdef" for character in self.capsule_digest
        ):
            raise ValueError("typed process-boundary capsule digest is invalid")


@dataclass(frozen=True)
class ProcessBoundaryRequest:
    """Exact Product Attempt identity submitted to the process-boundary resolver."""

    context: ProcessBoundaryContext
    provider_id: str
    profile_id: str
    invocation_key: ProviderInvocationKey

    def __post_init__(self) -> None:
        if type(self.context) is not ProcessBoundaryContext:
            raise TypeError("typed process-boundary request requires an exact owner context")
        if not self.provider_id or not self.profile_id:
            raise ValueError("typed process-boundary provider and profile IDs are required")
        if type(self.invocation_key) is not ProviderInvocationKey:
            raise TypeError("typed process-boundary request requires an exact invocation key")


@dataclass(frozen=True)
class ProcessBoundaryProofV2:
    """Concrete proof for one exact typed Attempt boundary request."""

    request: ProcessBoundaryRequest
    process_use_id: str
    unit_name: str
    empty: bool
    detail: str = ""

    def __post_init__(self) -> None:
        if type(self.request) is not ProcessBoundaryRequest:
            raise TypeError("typed process-boundary proof must echo an exact request")
        if not self.process_use_id or not self.unit_name:
            raise ValueError("typed process-boundary proof identities are required")
        if type(self.empty) is not bool or not isinstance(self.detail, str):
            raise TypeError("typed process-boundary proof fields are invalid")


# A configured typed resolver is authoritative; its candidate is consumed separately.
ProcessBoundaryV2 = Callable[[ProcessBoundaryRequest], Awaitable[ProcessBoundaryProofV2]]
ProcessBoundaryProofConsumerV2 = Callable[
    [ProcessBoundaryRequest, ProcessBoundaryProofV2], Awaitable[bool]
]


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
    # Quota wait: the next observation is due this long after the earliest reset hint (a hint is
    # never proof of availability); an unknown observation backs off exponentially.
    quota_check_delay_seconds: int = 60
    quota_backoff_seconds: int = 300
    quota_backoff_max_seconds: int = 3600

    def __post_init__(self) -> None:
        if self.quota_check_delay_seconds < 0:
            raise ValueError("quota_check_delay_seconds cannot be negative")
        if not 1 <= self.quota_backoff_seconds <= self.quota_backoff_max_seconds <= 86400:
            raise ValueError("quota backoff must satisfy 1 <= base <= max <= 86400")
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
    "DISPATCH_FENCED",
    "WAITING_FOR_APPROVAL",
    "WAITING_FOR_QUOTA",
    "OBSERVATION_FAILED",
    "CLOSED",
    "RECOVERING",
]


@dataclass(frozen=True)
class RunnerOutcome:
    """Where one explicit runner call stopped; the stores stay authoritative.

    WAITING_FOR_APPROVAL: the change report is published and the user's review is awaited.
    WAITING_FOR_QUOTA: no Agent was eligible; `reset_hint` is the earliest hint (never proof) and
    `next_check_at` is when the Runtime owner should call `run` again (see `due_quota_waits`).
    OBSERVATION_FAILED: no eligible Agent was found because at least one quota observation failed
    or remained unresolved; no quota wait or execution state is written.
    CLOSED: the Task is terminal (`closure` is set when this call closed it).
    RECOVERING: an interrupted Attempt is not resolved yet: the process boundary is missing or
    not proven, or an authorized action has an unknown outcome and the user must reconcile.
    """

    status: RunnerStatus
    task_state: TaskState
    reset_hint: datetime | None = None
    closure: TaskClosure | None = None
    detail: str = ""
    next_check_at: datetime | None = None


@dataclass(frozen=True)
class RecoveryOutcome:
    """Recovery-only result; READY means no existing fact needs reconciliation before run()."""

    status: Literal["READY", "RECOVERING"]
    task_state: TaskState
    detail: str = ""
    process_boundary: Literal["NOT_REQUIRED", "PROVEN_EMPTY", "UNPROVEN"] = "NOT_REQUIRED"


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


@dataclass(frozen=True)
class QuotaObservationFailure:
    """At least one observation failed or was unresolved during selection."""

    account_id_sha256: str | None = field(default=None, repr=False)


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
    "BoundaryProof",
    "CandidateAdmission",
    "ProcessBoundaryContext",
    "ProcessBoundaryProofV2",
    "ProcessBoundaryRequest",
    "ProcessBoundaryV2",
    "ProcessBoundaryProofConsumerV2",
    "NoEligibleAgent",
    "ProcessBoundary",
    "ProductRunnerError",
    "ProductRunnerSettings",
    "QuotaObservationFailure",
    "RecoveryOutcome",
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
