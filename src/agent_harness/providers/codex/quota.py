"""Read-only Codex quota observation for one profile.

Starts one short-lived `codex app-server` for a Harness-owned profile home, sends only
`initialize`, `initialized`, `config/read`, `account/read` and `account/rateLimits/read`
(through the method policy), maps the answer to a `QuotaObservation` and always closes the
process. It never starts a thread or turn, never calls a login, switch or reset-credit method
and never retries. Percentages and reset times are never used to infer recovery. See
docs/CODEX_QUOTA.md.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import stat
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.providers.codex.client import (
    AppServerClient,
    AppServerError,
    ClientLimits,
    ExternalAppServerClient,
    ExternalAppServerJoinReceipt,
    LaunchSpec,
    PolicyDeniedError,
    ProtocolViolationError,
    TerminationReport,
    external_session_join_receipt_matches,
)
from agent_harness.providers.codex.credential_eligibility import (
    CredentialNotEligibleError,
    EligibleCredentialGrant,
    confirm_launch_identity,
    reconcile_own_refresh,
    require_eligible_credential,
)
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.providers.codex.jsonrpc import JsonRpcError
from agent_harness.providers.codex.launch import (
    LaunchBoundaryUnavailableError,
    LeftoverUnitError,
    ProfileBusy,
    ProfileHolder,
    ProfileLock,
    ScopeLaunch,
    ScopeSettings,
    acquire_profile,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.method_policy import check_outgoing
from agent_harness.providers.codex.process_use_launch import new_quota_launch_context
from agent_harness.providers.codex.profile_home import (
    CodexAuthFileIdentity,
    CodexProfileLayout,
    prepare_launch,
    validate_config_read_layers,
    verify_auth_file_identity,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    verify_capsule_physical_identities,
)
from agent_harness.runtime.product_process_use_pump import (
    ProductProcessUseRequestCancelled,
    ProductProcessUseRequestRejected,
)
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    OwnerProcessUsePort,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
)
from agent_harness.state.invocations import ProcessUseJournalStore

logger = logging.getLogger(__name__)

AccountKind = Literal["chatgpt", "apiKey", "amazonBedrock", "gcp"]
UnknownReason = Literal[
    "AUTH_REQUIRED",
    "NO_ACCOUNT",
    "UNSUPPORTED_ACCOUNT",
    "QUOTA_NOT_APPLICABLE",
    "INCOMPLETE_SNAPSHOT",
    "OTHER_BUCKET_REACHED",
]

_KNOWN_ACCOUNTS: frozenset[str] = frozenset({"chatgpt", "apiKey", "amazonBedrock", "gcp"})
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}$")
_OPAQUE_ID = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_VERSION = re.compile(r"/([0-9][A-Za-z0-9_.+-]{0,63})")
_CREDITS_DEPLETED = frozenset(
    {"workspace_owner_credits_depleted", "workspace_member_credits_depleted"}
)
_AUTH_ERROR_CODE = -32600
# Plan types (all present in the 0.166.0 PlanType enum) for which usage is included in a
# subscription. Anything else (unknown, *_cbp_*, sci, ent26, future values) is not assumed.
_SUBSCRIPTION_PLANS = frozenset(
    {"free", "go", "plus", "pro", "prolite", "promax", "team", "business", "enterprise", "edu"}
)


class CodexQuotaError(Exception):
    """Base class of typed quota observation failures (messages carry no provider output)."""


class CodexQuotaProcessError(CodexQuotaError):
    """The app-server could not be started, died, timed out or could not be contained."""


class CodexQuotaBoundaryError(CodexQuotaProcessError):
    """The owned process boundary (systemd user scope) could not be created or cleaned up."""

    code = "LAUNCH_BOUNDARY_UNAVAILABLE"


class CodexQuotaProfileBusyError(CodexQuotaError):
    """Another execution holds the profile lock; the profile is not eligible now."""

    def __init__(self, profile_id: str, holder: ProfileHolder) -> None:
        super().__init__("profile is busy")
        self.profile_id = profile_id
        self.holder = holder


class CodexQuotaCredentialNotEligibleError(CodexQuotaError):
    """The profile's credential is not ELIGIBLE with its pinned auth-file identity.

    Raised before any process start. It is not a quota or provider observation: no availability
    is inferred from it. `reason` is a fixed code and nothing else is exposed.
    """

    def __init__(self, profile_id: str, reason: str) -> None:
        super().__init__("Codex credential is not eligible")
        self.profile_id = profile_id
        self.reason = reason


class CodexQuotaUnscopedError(CodexQuotaError):
    """The settings carry no scope; the scoped observation entry point refuses to run."""


class CodexQuotaProtocolError(CodexQuotaError):
    """The app-server answered with an error or a shape the observer cannot accept."""


@dataclass(frozen=True)
class CodexQuotaSettings:
    """Explicit inputs of one observation. Nothing is read from the environment."""

    codex_binary: Path
    profiles_root: Path
    path: str
    limits: ClientLimits = field(default_factory=ClientLimits)
    # Opt-in boundary: when set, the observation takes the profile lock and runs the app-server
    # in a systemd user scope. Context-free calls clear leftovers; journaled calls only inventory
    # them and refuse if any profile scope remains. None keeps the direct, unlocked launch.
    scope: ScopeSettings | None = None
    process_use_capsule: RecoveryCapsuleV2 | None = None
    process_use_journal: ProcessUseJournalStore | None = None
    # Catalog account hash of the profile; None means no hash is recorded (no check).
    expected_account_id_sha256: str | None = None
    # Receives a completed observation while the profile lock is still held. Its failures are
    # suppressed: they never change, delay or raise out of the observation.
    observation_sink: Callable[[CodexQuotaResult], None] | None = None

    def __post_init__(self) -> None:
        if (self.process_use_capsule is None) != (self.process_use_journal is None):
            raise ValueError("process-use capsule and journal must be configured together")
        if self.scope is None and self.process_use_capsule is not None:
            raise ValueError("process-use quota context requires scope settings")


def scoped_quota_settings(
    codex_binary: Path,
    profiles_root: Path,
    path: str,
    *,
    scope: ScopeSettings | None = None,
    limits: ClientLimits | None = None,
    process_use_capsule: RecoveryCapsuleV2 | None = None,
    process_use_journal: ProcessUseJournalStore | None = None,
    expected_account_id_sha256: str | None = None,
    observation_sink: Callable[[CodexQuotaResult], None] | None = None,
) -> CodexQuotaSettings:
    """The construction path for any live use: the scope is always set (default settings)."""
    return CodexQuotaSettings(
        codex_binary,
        profiles_root,
        path,
        limits=limits if limits is not None else ClientLimits(),
        scope=scope if scope is not None else ScopeSettings(),
        process_use_capsule=process_use_capsule,
        process_use_journal=process_use_journal,
        expected_account_id_sha256=expected_account_id_sha256,
        observation_sink=observation_sink,
    )


@dataclass(frozen=True)
class CodexQuotaWindow:
    """Raw numbers of one rate-limit window (resets_at is unix seconds)."""

    used_percent: int
    window_duration_mins: int | None
    resets_at: int | None


@dataclass(frozen=True)
class CodexQuotaBucket:
    """One entry of `rateLimitsByLimitId` (raw windows and reached type only)."""

    limit_id: str | None
    primary: CodexQuotaWindow | None
    secondary: CodexQuotaWindow | None
    rate_limit_reached_type: str | None


@dataclass(frozen=True)
class CodexQuotaSnapshot:
    """Display and bucket-identity data; carries no email, workspace name or token."""

    account_kind: AccountKind
    plan_type: str | None
    limit_id: str | None
    primary: CodexQuotaWindow | None
    secondary: CodexQuotaWindow | None
    rate_limit_reached_type: str | None
    ordinary_usage_allowed: bool | None
    has_credits: bool | None
    credits_unlimited: bool | None
    spend_control_reached: bool | None
    account_id_sha256: str | None
    buckets: tuple[CodexQuotaBucket, ...] = ()


@dataclass(frozen=True)
class CodexQuotaResult:
    """The contract observation plus the raw details kept beside it."""

    observation: QuotaObservation
    snapshot: CodexQuotaSnapshot | None
    unknown_reason: UnknownReason | None
    cli_version: str
    observed_at: datetime


def _mapping(value: object) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _bool_or_none(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _token_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and _TOKEN.match(value) else None


def _cli_version(initialize_result: Mapping[str, Any] | None) -> str:
    agent = initialize_result.get("userAgent") if initialize_result is not None else None
    if isinstance(agent, str):
        match = _VERSION.search(agent.split(" ", 1)[0])
        if match:
            return match.group(1)
    return "unknown"


def _window(value: object) -> CodexQuotaWindow | None:
    data = _mapping(value)
    if data is None:
        return None
    used = _int_or_none(data.get("usedPercent"))
    if used is None:
        return None
    return CodexQuotaWindow(
        used_percent=used,
        window_duration_mins=_int_or_none(data.get("windowDurationMins")),
        resets_at=_int_or_none(data.get("resetsAt")),
    )


def _to_utc(epoch_seconds: int) -> datetime | None:
    try:
        return datetime.fromtimestamp(epoch_seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _reset_hint(windows: tuple[CodexQuotaWindow | None, ...]) -> datetime | None:
    """Latest reset of the windows reported as fully used; a hint, never a recovery proof."""
    stamps = [
        w.resets_at
        for w in windows
        if w is not None and w.used_percent >= 100 and w.resets_at is not None
    ]
    return _to_utc(max(stamps)) if stamps else None


def _evidence(reference: str, observed_at: datetime) -> ProviderObservationEvidence:
    return ProviderObservationEvidence(
        source="READ_ONLY_SNAPSHOT", reference=reference, observed_at=observed_at
    )


def _signal_shape_ok(snap: Mapping[str, Any]) -> bool:
    """credits, spendControlReached and individualLimit have their schema shapes (or are null)."""
    credits = snap.get("credits")
    if credits is not None:
        data = _mapping(credits)
        if (
            data is None
            or not isinstance(data.get("hasCredits"), bool)
            or not isinstance(data.get("unlimited"), bool)
        ):
            return False
    spend = snap.get("spendControlReached")
    if spend is not None and not isinstance(spend, bool):
        return False
    limit = snap.get("individualLimit")
    return limit is None or isinstance(limit, Mapping)


def _snapshot_billing_signal(snap: Mapping[str, Any]) -> Literal["METERED", "UNKNOWN"] | None:
    """METERED or UNKNOWN when this bucket suggests metered usage; None when it shows none."""
    if not _signal_shape_ok(snap):
        return "UNKNOWN"
    reached = snap.get("rateLimitReachedType")
    if isinstance(reached, str) and reached in _CREDITS_DEPLETED:
        return "METERED"
    credits = _mapping(snap.get("credits"))
    if credits is not None and (credits["unlimited"] is True or credits["hasCredits"] is True):
        return "METERED"
    if snap.get("individualLimit") is not None or snap.get("spendControlReached") is True:
        return "UNKNOWN"
    return None


def _plan_verdict(plan_types: tuple[object, ...]) -> Literal["METERED", "UNKNOWN"] | None:
    """Allowlist: only known subscription plans pass; usage-based plans are metered."""
    present = [p for p in plan_types if p is not None]
    if any(isinstance(p, str) and "usage_based" in p for p in present):
        return "METERED"
    if not present or any(not isinstance(p, str) or p not in _SUBSCRIPTION_PLANS for p in present):
        return "UNKNOWN"
    return None


def _classify_chatgpt_billing(
    plan_types: tuple[object, ...],
    snapshots: tuple[Mapping[str, Any], ...],
    malformed_buckets: bool,
) -> Literal["SUBSCRIPTION_INCLUDED", "METERED", "UNKNOWN"]:
    """Fail closed: SUBSCRIPTION_INCLUDED only when no bucket suggests metered usage."""
    plan = _plan_verdict(plan_types)
    signals = [_snapshot_billing_signal(snap) for snap in snapshots]
    if plan == "METERED" or "METERED" in signals:
        return "METERED"
    if plan == "UNKNOWN" or malformed_buckets or "UNKNOWN" in signals:
        return "UNKNOWN"
    return "SUBSCRIPTION_INCLUDED"


def _reached_text(reached: object) -> str | None:
    if reached is None:
        return None
    return _token_or_none(reached) or "unrecognized"


def _buckets(
    raw: object,
) -> tuple[tuple[CodexQuotaBucket, ...], tuple[Mapping[str, Any], ...], bool]:
    """Summaries and raw mappings of rateLimitsByLimitId; the flag marks unreadable data."""
    if raw is None:
        return (), (), False
    table = _mapping(raw)
    if table is None:
        return (), (), True
    summaries: list[CodexQuotaBucket] = []
    mappings: list[Mapping[str, Any]] = []
    malformed = False
    for key in sorted(table, key=str):
        entry = _mapping(table[key])
        if entry is None:
            malformed = True
            continue
        mappings.append(entry)
        summaries.append(
            CodexQuotaBucket(
                limit_id=_token_or_none(entry.get("limitId")) or _token_or_none(key),
                primary=_window(entry.get("primary")),
                secondary=_window(entry.get("secondary")),
                rate_limit_reached_type=_reached_text(entry.get("rateLimitReachedType")),
            )
        )
    return tuple(summaries), tuple(mappings), malformed


def _unknown_result(
    reason: UnknownReason,
    *,
    cli_version: str,
    now: datetime,
    snapshot: CodexQuotaSnapshot | None = None,
    metered_evidence: str | None = None,
) -> CodexQuotaResult:
    billing: Literal["METERED", "UNKNOWN"] = "UNKNOWN"
    billing_evidence = None
    if metered_evidence is not None:
        billing = "METERED"
        billing_evidence = _evidence(metered_evidence, now)
    observation = QuotaObservation(
        availability="UNKNOWN", billing=billing, billing_evidence=billing_evidence
    )
    return CodexQuotaResult(observation, snapshot, reason, cli_version, now)


def _map_rate_limits(
    account: Mapping[str, Any],
    response: object,
    *,
    cli_version: str,
    now: datetime,
) -> CodexQuotaResult:
    body = _mapping(response)
    snap = _mapping(body.get("rateLimits")) if body is not None else None
    if body is None or snap is None:
        raise CodexQuotaProtocolError("account/rateLimits/read result has no rateLimits object")
    reference = f"codex app-server account/rateLimits/read {cli_version}"
    billing_reference = f"codex app-server account/read + account/rateLimits/read {cli_version}"

    plan = _token_or_none(snap.get("planType")) or _token_or_none(account.get("planType"))
    reached = snap.get("rateLimitReachedType")
    allowed = _bool_or_none(body.get("ordinaryUsageAllowed"))
    credits = _mapping(snap.get("credits"))
    spend_reached = _bool_or_none(snap.get("spendControlReached"))
    bucket_summaries, bucket_maps, malformed_buckets = _buckets(body.get("rateLimitsByLimitId"))
    primary = _window(snap.get("primary"))
    secondary = _window(snap.get("secondary"))
    account_id = body.get("accountId")
    detail = CodexQuotaSnapshot(
        account_kind="chatgpt",
        plan_type=plan,
        limit_id=_token_or_none(snap.get("limitId")),
        primary=primary,
        secondary=secondary,
        rate_limit_reached_type=_reached_text(reached),
        ordinary_usage_allowed=allowed,
        has_credits=_bool_or_none(credits.get("hasCredits")) if credits is not None else None,
        credits_unlimited=_bool_or_none(credits.get("unlimited")) if credits is not None else None,
        spend_control_reached=spend_reached,
        account_id_sha256=(
            hashlib.sha256(account_id.encode("utf-8")).hexdigest()
            if isinstance(account_id, str) and account_id
            else None
        ),
        buckets=bucket_summaries,
    )

    other_reached = any(m.get("rateLimitReachedType") is not None for m in bucket_maps)
    malformed_signals = not all(_signal_shape_ok(m) for m in (snap, *bucket_maps))
    availability: Literal["AVAILABLE", "EXHAUSTED", "UNKNOWN"]
    reset_at: datetime | None = None
    if reached is not None or allowed is False:
        availability = "EXHAUSTED"
        reset_at = _reset_hint((primary, secondary))
    elif other_reached or malformed_buckets or malformed_signals:
        # A reached signal in a non-primary bucket or unreadable data is never AVAILABLE.
        availability = "UNKNOWN"
    elif allowed is True:
        availability = "AVAILABLE"
    else:
        availability = "UNKNOWN"

    billing = _classify_chatgpt_billing(
        (
            snap.get("planType"),
            account.get("planType"),
            *(m.get("planType") for m in bucket_maps),
        ),
        (snap, *bucket_maps),
        malformed_buckets,
    )
    observation = QuotaObservation(
        availability=availability,
        observed_at=now,
        reset_at=reset_at,
        billing=billing,
        quota_evidence=_evidence(reference, now),
        billing_evidence=_evidence(billing_reference, now) if billing != "UNKNOWN" else None,
    )
    reason: UnknownReason | None = None
    if availability == "UNKNOWN":
        reason = "OTHER_BUCKET_REACHED" if other_reached else "INCOMPLETE_SNAPSHOT"
    return CodexQuotaResult(observation, detail, reason, cli_version, now)


def subscription_guard_safe(
    account: Mapping[str, Any], response: object, *, require_ordinary_usage: bool = True
) -> bool:
    """Return whether raw rate-limit data proves subscription-only use is below margin."""
    body = _mapping(response)
    limits = _mapping(body.get("rateLimits")) if body is not None else None
    if body is None or limits is None:
        return False
    if require_ordinary_usage and body.get("ordinaryUsageAllowed") is not True:
        return False
    if not require_ordinary_usage and "ordinaryUsageAllowed" in body:
        # Notifications do not carry this account-level permission signal.
        return False

    def checked_windows(raw: Mapping[str, Any]) -> tuple[bool, list[int]]:
        values: list[int] = []
        for name in ("primary", "secondary"):
            if name not in raw or raw[name] is None:
                continue
            window = _mapping(raw[name])
            if window is None:
                return False, values
            used = _int_or_none(window.get("usedPercent"))
            if used is None or not 0 <= used <= 100:
                return False, values
            for optional in ("windowDurationMins", "resetsAt"):
                value = window.get(optional)
                if value is not None and _int_or_none(value) is None:
                    return False, values
            values.append(used)
        return True, values

    valid, percentages = checked_windows(limits)
    if not valid or not percentages:
        return False
    buckets_raw = body.get("rateLimitsByLimitId")
    if buckets_raw is not None:
        buckets = _mapping(buckets_raw)
        if buckets is None:
            return False
        for value in buckets.values():
            bucket = _mapping(value)
            if bucket is None:
                return False
            bucket_valid, bucket_percentages = checked_windows(bucket)
            if not bucket_valid or not bucket_percentages:
                return False
            percentages.extend(bucket_percentages)
            if bucket.get("rateLimitReachedType") is not None:
                return False
            if bucket.get("planType") is not None and not isinstance(bucket.get("planType"), str):
                return False
            if not _signal_shape_ok(bucket):
                return False

    if limits.get("rateLimitReachedType") is not None:
        return False
    if not _signal_shape_ok(limits):
        return False
    bucket_summaries, bucket_maps, malformed_buckets = _buckets(buckets_raw)
    del bucket_summaries
    if malformed_buckets or any(
        bucket.get("rateLimitReachedType") is not None for bucket in bucket_maps
    ):
        return False
    if require_ordinary_usage:
        mapped = _map_rate_limits(account, response, cli_version="guard", now=datetime.now(UTC))
        if (
            mapped.observation.availability != "AVAILABLE"
            or mapped.observation.billing != "SUBSCRIPTION_INCLUDED"
        ):
            return False
    elif (
        _classify_chatgpt_billing(
            (limits.get("planType"), *(b.get("planType") for b in bucket_maps)),
            (limits, *bucket_maps),
            malformed_buckets,
        )
        != "SUBSCRIPTION_INCLUDED"
    ):
        return False
    return all(percent < 90 for percent in percentages)


def _now(clock: Callable[[], datetime] | None) -> datetime:
    value = clock() if clock is not None else datetime.now(UTC)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise CodexQuotaError("clock must return a timezone-aware datetime")
    return value.astimezone(UTC)


def _translate(exc: AppServerError) -> CodexQuotaError:
    if isinstance(exc, LaunchBoundaryUnavailableError):
        return CodexQuotaBoundaryError("process boundary unavailable")
    if isinstance(exc, ProtocolViolationError | PolicyDeniedError):
        return CodexQuotaProtocolError(f"app-server exchange refused: {type(exc).__name__}")
    return CodexQuotaProcessError(f"app-server failed: {type(exc).__name__}")


def _is_auth_required(exc: JsonRpcError) -> bool:
    return exc.code == _AUTH_ERROR_CODE and "authentication required" in exc.message.lower()


async def observe_codex_quota(
    settings: CodexQuotaSettings,
    profile_id: str,
    *,
    clock: Callable[[], datetime] | None = None,
) -> CodexQuotaResult:
    """Observe one profile's quota without a model turn; never retries.

    Raises CodexQuotaProcessError or CodexQuotaProtocolError for transport, process and
    protocol failures. Profile-home errors (CodexProfileHomeError, including
    CodexConfigLayerError for a foreign config layer) propagate unchanged. Authentication
    required is a result (availability UNKNOWN, reason AUTH_REQUIRED), not an exception.
    """
    if settings.scope is None and (
        settings.process_use_capsule is not None or settings.process_use_journal is not None
    ):
        raise CodexQuotaUnscopedError("process-use quota context requires scope settings")
    lock = None
    if settings.scope is not None:
        try:
            if (
                settings.process_use_capsule is not None
                and settings.process_use_journal is not None
            ):
                acquired = acquire_profile_lock_only(settings.profiles_root, profile_id)
            else:
                acquired = await acquire_profile(settings.scope, settings.profiles_root, profile_id)
        except (LaunchBoundaryUnavailableError, LeftoverUnitError):
            raise CodexQuotaBoundaryError("process boundary unavailable") from None
        if isinstance(acquired, ProfileBusy):
            raise CodexQuotaProfileBusyError(acquired.profile_id, acquired.holder)
        lock = acquired
    try:
        result = await _observe_locked(settings, profile_id, clock, lock)
        if lock is not None:
            _publish_observation(settings, result)
        return result
    finally:
        if lock is not None:
            lock.release()


def _publish_observation(settings: CodexQuotaSettings, result: CodexQuotaResult) -> None:
    """Hand a completed observation to the sink; called only while the profile lock is held."""
    sink = settings.observation_sink
    if sink is None:
        return
    with suppress(Exception):
        sink(result)


async def observe_codex_quota_scoped(
    settings: CodexQuotaSettings,
    profile_id: str,
    *,
    clock: Callable[[], datetime] | None = None,
) -> CodexQuotaResult:
    """`observe_codex_quota` for live use: refuses settings without a scope.

    Nothing is created or started when the guard fires. The runner calls this entry point,
    never `observe_codex_quota` with an unscoped `CodexQuotaSettings`, so a quota observation
    can never run outside the profile lock and the owned process boundary.
    """
    if settings.scope is None:
        raise CodexQuotaUnscopedError("quota observation requires scope settings")
    return await observe_codex_quota(settings, profile_id, clock=clock)


async def observe_codex_quota_owner(
    settings: CodexQuotaSettings,
    profile_id: str,
    observation_id: str,
    owner_process_use_port: OwnerProcessUsePort,
    *,
    clock: Callable[[], datetime] | None = None,
) -> CodexQuotaResult:
    """Observe quota through an owner-held process-use boundary and exact observation ID."""
    capsule = settings.process_use_capsule
    journal = settings.process_use_journal
    if settings.scope is None or capsule is None or journal is None:
        raise CodexQuotaUnscopedError("owner quota observation requires scope and process-use pins")
    if (
        type(capsule) is not RecoveryCapsuleV2
        or type(profile_id) is not str
        or not any(item.profile_id == profile_id for item in capsule.profiles)
        or not any(
            selected_profile == profile_id for _, selected_profile in capsule.project_profiles
        )
    ):
        raise CodexQuotaBoundaryError("quota profile is absent from the process-use capsule")
    if (
        type(observation_id) is not str
        or len(observation_id) > 64
        or not _OPAQUE_ID.fullmatch(observation_id)
        or not callable(getattr(owner_process_use_port, "request_launch", None))
        or not callable(getattr(owner_process_use_port, "request_resolution", None))
        or not callable(getattr(journal, "create_process_use_intent", None))
        or not callable(getattr(journal, "append_process_use_event", None))
        or not callable(getattr(journal, "get_process_use", None))
    ):
        raise CodexQuotaBoundaryError("owner quota request identity or port is invalid")
    codex = next((item for item in capsule.executables if item.name == "codex"), None)
    if (
        codex is None
        or capsule.provider_runtime_digest is None
        or str(settings.codex_binary) != codex.identity.physical.path
        or str(settings.profiles_root) != capsule.profiles_root.path
        or settings.scope.systemd_run != Path(capsule.scope.systemd_run)
        or settings.scope.systemctl != Path(capsule.scope.systemctl)
        or settings.scope.env_binary != Path(capsule.scope.env_binary)
        or settings.scope.launcher_path != capsule.scope.launcher_path
        or settings.scope.runtime_dir != Path(capsule.scope.runtime_dir)
        or settings.scope.cgroup_root != Path(capsule.cgroup_root.path)
        or settings.scope.command_timeout != capsule.scope.command_timeout
        or settings.scope.stop_timeout != capsule.scope.stop_timeout
        or settings.scope.kill_wait != capsule.scope.kill_wait
        or settings.scope.join_timeout != capsule.scope.join_timeout
        or settings.scope.poll_interval != capsule.scope.poll_interval
        or settings.limits != ClientLimits(**capsule.client.model_dump())
    ):
        raise CodexQuotaBoundaryError("quota settings differ from the process-use capsule")
    try:
        verify_capsule_physical_identities(capsule)
    except (OSError, ValueError):
        raise CodexQuotaBoundaryError("quota process-use pins are invalid") from None

    try:
        lock = acquire_profile_lock_only(settings.profiles_root, profile_id)
    except (LaunchBoundaryUnavailableError, LeftoverUnitError):
        raise CodexQuotaBoundaryError("profile lock is unavailable") from None
    if isinstance(lock, ProfileBusy):
        raise CodexQuotaProfileBusyError(lock.profile_id, lock.holder)

    launch_entered = False
    launch_refused = False
    resolved = False
    client: ExternalAppServerClient | None = None
    try:
        grant = _require_quota_credential(settings.profiles_root, profile_id)
        launch = prepare_launch(
            settings.profiles_root, profile_id, settings.codex_binary, path=settings.path
        )
        _confirm_quota_credential(grant, launch.auth_file_identity)
        profile = next(item for item in capsule.profiles if item.profile_id == profile_id)
        lock_stat = os.fstat(lock.fd)
        lock_identity = HeldProfileLockIdentity(
            profile_id=profile_id,
            device=lock_stat.st_dev,
            inode=lock_stat.st_ino,
            uid=lock_stat.st_uid,
            file_type=stat.S_IFMT(lock_stat.st_mode),
            mode=stat.S_IMODE(lock_stat.st_mode),
            link_count=lock_stat.st_nlink,
        )
        if (
            not lock.held
            or lock.profile_id != profile_id
            or lock.path != Path(profile.lock.path)
            or lock_identity.device != profile.lock.device
            or lock_identity.inode != profile.lock.inode
            or lock_identity.uid != profile.lock.owner_uid
            or lock_identity.file_type != stat.S_IFREG
            or lock_identity.mode != profile.lock.mode
            or lock_identity.link_count != 1
        ):
            raise CodexQuotaBoundaryError("held quota profile lock differs from the capsule")
        request = QuotaProcessUseLaunchRequest(
            request_id=f"owner.quota.request.{secrets.token_hex(16)}",
            runtime_id=capsule.runtime_id,
            generation_id=str(capsule.candidate_generation),
            capsule_digest=capsule_sha256(capsule),
            provider_id=PROVIDER_ID,
            profile_id=profile_id,
            settings_digest=capsule.provider_runtime_digest,
            argv=launch.argv,
            environment=launch.env,
            cwd=str(launch.layout.home),
            profile_lock=lock_identity,
            observation_id=observation_id,
        )
        if (
            request.runtime_id != capsule.runtime_id
            or request.generation_id != str(capsule.candidate_generation)
            or request.capsule_digest != capsule_sha256(capsule)
            or request.provider_id != PROVIDER_ID
            or request.profile_id != profile_id
            or request.settings_digest != capsule.provider_runtime_digest
            or request.observation_id != observation_id
            or request.argv[0] != codex.identity.physical.path
            or request.cwd != profile.home.path
            or request.profile_lock != lock_identity
        ):
            raise CodexQuotaBoundaryError("quota launch request differs from the process-use pins")
        verify_auth_file_identity(launch.layout, launch.auth_file_identity)
        launch_entered = True
        try:
            placement = await owner_process_use_port.request_launch(request, lock_source=lock)
        except ProductProcessUseRequestRejected as error:
            if type(error) is ProductProcessUseRequestRejected:
                launch_refused = True
            raise
        except ProductProcessUseRequestCancelled as error:
            if type(error) is ProductProcessUseRequestCancelled:
                launch_refused = True
            raise
        if type(placement) is not ProcessUseLaunchPlacement or (
            placement.request_id != request.request_id
        ):
            raise CodexQuotaBoundaryError("owner quota placement differs from its request")
        client = ExternalAppServerClient(
            placement.streams,
            check_outgoing=check_outgoing,
            limits=settings.limits,
        )

        observation: CodexQuotaResult | None = None
        failure: BaseException | None = None
        try:
            observation = await _observe(cast(AppServerClient[Any], client), launch.layout, clock)
        except BaseException as error:
            failure = error
        resolution: Literal["FINISH", "ABORT"] = "ABORT" if failure is not None else "FINISH"
        try:
            receipt, cleanup_cancelled = await _quota_cleanup(client)
            if cleanup_cancelled:
                resolution = "ABORT"
            if not external_session_join_receipt_matches(placement.streams, receipt):
                raise CodexQuotaBoundaryError("quota session join differs from its streams")
            resolution_request = ProcessUseResolutionRequest(
                request_id=placement.request_id,
                result_id=placement.result_id,
                resolution=resolution,
            )
            reply = await owner_process_use_port.request_resolution(
                resolution_request, session_join=receipt
            )
            if (
                type(reply) is not ProcessUseTerminalReply
                or reply.request_id != resolution_request.request_id
                or reply.result_id != resolution_request.result_id
                or reply.resolution != "RESOLVED"
            ):
                raise CodexQuotaBoundaryError("owner quota resolution was not confirmed")
            resolved = True
        except BaseException:
            raise
        _reconcile_quota_refresh(settings, profile_id, lock, observation)
        if cleanup_cancelled:
            raise asyncio.CancelledError
        if failure is not None:
            raise failure
        assert observation is not None
        _publish_observation(settings, observation)
        return observation
    finally:
        if not launch_entered or launch_refused or resolved:
            lock.release()


async def _quota_cleanup(
    client: ExternalAppServerClient,
) -> tuple[ExternalAppServerJoinReceipt, bool]:
    """Join external protocol tasks despite cancellation, preserving the join capability."""
    cleanup = asyncio.create_task(client.close())
    cancelled = False
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    try:
        receipt = cleanup.result()
    except asyncio.CancelledError:
        cancelled = True
        receipt = client.join_receipt
    if type(receipt) is not ExternalAppServerJoinReceipt:
        raise CodexQuotaBoundaryError("quota session did not return a joined receipt")
    return receipt, cancelled


def _require_quota_credential(profiles_root: Path, profile_id: str) -> EligibleCredentialGrant:
    try:
        return require_eligible_credential(profiles_root, profile_id, operation="QUOTA")
    except CredentialNotEligibleError as refusal:
        raise CodexQuotaCredentialNotEligibleError(profile_id, refusal.code) from None


def _confirm_quota_credential(
    grant: EligibleCredentialGrant, launch_identity: CodexAuthFileIdentity | None
) -> None:
    try:
        confirm_launch_identity(grant, launch_identity)
    except CredentialNotEligibleError as refusal:
        raise CodexQuotaCredentialNotEligibleError(grant.profile_id, refusal.code) from None


def _reconcile_quota_refresh(
    settings: CodexQuotaSettings,
    profile_id: str,
    lock: ProfileLock,
    result: CodexQuotaResult | None,
) -> None:
    """The quota child has exited under the held lock: accept a token refresh it made."""
    snapshot = result.snapshot if result is not None else None
    reconcile_own_refresh(
        settings.profiles_root,
        profile_id,
        lock,
        observed_account_hash=snapshot.account_id_sha256 if snapshot is not None else None,
        expected_account_hash=settings.expected_account_id_sha256,
    )


async def _observe_locked(
    settings: CodexQuotaSettings,
    profile_id: str,
    clock: Callable[[], datetime] | None,
    lock: ProfileLock | None,
) -> CodexQuotaResult:
    grant = _require_quota_credential(settings.profiles_root, profile_id)
    launch = prepare_launch(
        settings.profiles_root, profile_id, settings.codex_binary, path=settings.path
    )
    _confirm_quota_credential(grant, launch.auth_file_identity)
    verify_auth_file_identity(launch.layout, launch.auth_file_identity)
    scope = None
    if lock is not None and settings.scope is not None:
        if settings.process_use_capsule is not None and settings.process_use_journal is not None:
            process_use_context = new_quota_launch_context(
                settings.process_use_capsule,
                settings.process_use_journal,
                f"codex.quota.{secrets.token_hex(16)}",
                profile_id,
            )
            scope = ScopeLaunch(
                settings.scope,
                lock,
                process_use_context.identity.launch_token,
                process_use_context,
            )
        else:
            scope = ScopeLaunch(settings.scope, lock, f"quota{secrets.token_hex(8)}")
    spec = LaunchSpec(argv=launch.argv, env=launch.env, cwd=str(launch.layout.home), scope=scope)
    client: AppServerClient[TerminationReport] = AppServerClient(
        spec, check_outgoing=check_outgoing, limits=settings.limits
    )
    result: CodexQuotaResult | None = None
    failure: BaseException | None = None
    try:
        result = await _observe(client, launch.layout, clock)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        # close() finishes teardown even when this task is being cancelled.
        report = await client.close()
        if not report.group_gone:
            message = "app-server process containment could not be verified"
            if failure is None or isinstance(failure, Exception):
                # Never drop it: the original failure (if any) stays as the cause.
                if settings.scope is not None:
                    raise CodexQuotaBoundaryError(message) from failure
                raise CodexQuotaProcessError(message) from failure
            logger.error(message)  # cancellation must keep propagating
        elif lock is not None:
            _reconcile_quota_refresh(settings, profile_id, lock, result)
    assert result is not None
    return result


async def observe_started_client(
    client: AppServerClient[Any],
    layout: CodexProfileLayout,
    *,
    expected_cli_version: str,
) -> CodexQuotaResult:
    """Run the read-only exchange on a not yet started client without any eligibility gate.

    For the credential verifier only: it checks the pinned userAgent version right after
    `initialize` and before `account/read`. The caller owns the profile lock and `close()`.
    """
    return await _observe(client, layout, None, expected_cli_version=expected_cli_version)


async def _observe(
    client: AppServerClient[Any],
    layout: CodexProfileLayout,
    clock: Callable[[], datetime] | None,
    *,
    expected_cli_version: str | None = None,
) -> CodexQuotaResult:
    try:
        initialize_result = await client.start()
        cli_version = _cli_version(initialize_result)
        if expected_cli_version is not None and cli_version != expected_cli_version:
            raise CodexQuotaProtocolError("app-server version differs from the pinned version")
        config = await client.call("config/read", {"includeLayers": True})
        config_map = _mapping(config)
        if config_map is None:
            raise CodexQuotaProtocolError("config/read result is not an object")
        validate_config_read_layers(config_map, layout)
        account_result = _mapping(await client.call("account/read", {"refreshToken": False}))
        if account_result is None:
            raise CodexQuotaProtocolError("account/read result is not an object")
        account = _mapping(account_result.get("account"))
        now = _now(clock)
        if account is None:
            reason: UnknownReason = (
                "AUTH_REQUIRED"
                if account_result.get("requiresOpenaiAuth") is True
                else "NO_ACCOUNT"
            )
            return _unknown_result(reason, cli_version=cli_version, now=now)
        kind = account.get("type")
        if not isinstance(kind, str) or kind not in _KNOWN_ACCOUNTS:
            return _unknown_result("UNSUPPORTED_ACCOUNT", cli_version=cli_version, now=now)
        if kind != "chatgpt":
            # Quota windows exist only for ChatGPT plans; this account is billed per use.
            detail = CodexQuotaSnapshot(
                account_kind=kind,  # type: ignore[arg-type]
                plan_type=None,
                limit_id=None,
                primary=None,
                secondary=None,
                rate_limit_reached_type=None,
                ordinary_usage_allowed=None,
                has_credits=None,
                credits_unlimited=None,
                spend_control_reached=None,
                account_id_sha256=None,
            )
            return _unknown_result(
                "QUOTA_NOT_APPLICABLE",
                cli_version=cli_version,
                now=now,
                snapshot=detail,
                metered_evidence=f"codex app-server account/read {cli_version}",
            )
        try:
            limits = await client.call(
                "account/rateLimits/read",
                {"supportsLunaReserve": False, "excludeResetCreditDetails": True},
            )
        except JsonRpcError as exc:
            if _is_auth_required(exc):
                return _unknown_result("AUTH_REQUIRED", cli_version=cli_version, now=now)
            raise CodexQuotaProtocolError(
                f"account/rateLimits/read failed with code {exc.code}"
            ) from None
        now = _now(clock)
        return _map_rate_limits(account, limits, cli_version=cli_version, now=now)
    except JsonRpcError as exc:
        raise CodexQuotaProtocolError(f"app-server returned error code {exc.code}") from None
    except AppServerError as exc:
        raise _translate(exc) from None
