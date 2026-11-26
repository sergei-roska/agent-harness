"""Latest persisted Codex quota observation per profile (M2-U2), metadata only.

Two paths record an observation, both already performing one read-only `account/rateLimits/read`:
the explicit Check login path (`verify`, origin CHECK_LOGIN) and the Codex runner's quota observer
(origin RUNNER_OBSERVATION). When that read completes, its availability, billing class, reset hint
and window usage are kept here as the profile's latest observation. The file is
`<profiles_root>/<profile_id>/quota-observation.json`; it holds no credential bytes, no account
identifier (the catalog hash stays in the catalog), no plan or workspace names and no paths.

Writes replace the file atomically (temporary file, fsync, rename) and always run while the caller
holds the profile lock; the runner records from inside its observer, before the lock is released.
Reads never trust the file: a missing file means no observation, an invalid one is reported as
corrupt, and nothing is inferred from either. Freshness is computed at read time from `observed_at`
with `FRESHNESS_WINDOW`; a quota observation is always a past reading, never live remaining quota.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agent_harness.providers.codex.quota import CodexQuotaResult, CodexQuotaWindow

STORE_FILE_NAME: Final = "quota-observation.json"
# A stored observation older than this is shown as STALE. Documented tradeoff: 15 minutes is a
# display threshold only; it does not authorize or block any Task.
FRESHNESS_WINDOW: Final = timedelta(minutes=15)
_MAX_BYTES: Final = 4096

Freshness = Literal["FRESH", "STALE", "UNKNOWN"]


class QuotaObservationCorrupt(Exception):
    """The stored observation exists but cannot be read or does not match the fixed schema."""


class WindowUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    used_percent: int = Field(ge=0, le=100)
    window_minutes: int | None = Field(default=None, ge=1)


class QuotaObservationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    observed_at: AwareDatetime
    origin: Literal["CHECK_LOGIN", "RUNNER_OBSERVATION"]
    source: Literal["READ_ONLY_SNAPSHOT"]
    availability: Literal["AVAILABLE", "EXHAUSTED", "UNKNOWN"]
    billing: Literal["SUBSCRIPTION_INCLUDED", "METERED", "UNKNOWN"]
    reason_code: str | None = Field(default=None, pattern=r"^[A-Z_]{1,64}$")
    reset_at: AwareDatetime | None = None
    primary: WindowUsage | None = None
    secondary: WindowUsage | None = None


def _window(window: CodexQuotaWindow | None) -> WindowUsage | None:
    if window is None or not 0 <= window.used_percent <= 100:
        return None
    minutes = window.window_duration_mins
    if minutes is not None and minutes < 1:
        minutes = None
    return WindowUsage(used_percent=window.used_percent, window_minutes=minutes)


def record_from_result(
    result: CodexQuotaResult, origin: Literal["CHECK_LOGIN", "RUNNER_OBSERVATION"]
) -> QuotaObservationRecord | None:
    """The observation a quota read produced, or None when no rate-limit read completed."""
    observation = result.observation
    if observation.observed_at is None:
        return None
    snapshot = result.snapshot
    return QuotaObservationRecord(
        schema_version=1,
        observed_at=observation.observed_at,
        origin=origin,
        source="READ_ONLY_SNAPSHOT",
        availability=observation.availability,
        billing=observation.billing,
        reason_code=result.unknown_reason,
        reset_at=observation.reset_at,
        primary=_window(snapshot.primary) if snapshot is not None else None,
        secondary=_window(snapshot.secondary) if snapshot is not None else None,
    )


_VERSION_TEXT = re.compile(r"^[A-Za-z0-9._+-]{1,32}$")


def observed_version_of(verifier: object) -> str:
    """The CLI version a verification observed, for display only; "unknown" when not usable."""
    result = getattr(verifier, "observed_quota", None)
    if isinstance(result, CodexQuotaResult) and _VERSION_TEXT.fullmatch(result.cli_version):
        return result.cli_version
    return "unknown"


def observed_billing_of(
    verifier: object,
) -> Literal["SUBSCRIPTION_INCLUDED", "METERED", "UNKNOWN", "NOT_OBSERVED"]:
    """Return the billing classification from the verification observation."""
    result = getattr(verifier, "observed_quota", None)
    if isinstance(result, CodexQuotaResult):
        return result.observation.billing
    return "NOT_OBSERVED"


def record_check_observation(profile_dir: Path, verifier: object) -> bool:
    """Persist the read-only rate-limit snapshot of a Check login, if one completed.

    Called under the profile lock. A failed write only means no observation is shown; the check
    result itself is unaffected, so the caller learns just that nothing was recorded.
    """
    result = getattr(verifier, "observed_quota", None)
    if not isinstance(result, CodexQuotaResult):
        return False
    return _persist(profile_dir, result, "CHECK_LOGIN")


def record_runner_observation(profile_dir: Path, result: CodexQuotaResult) -> bool:
    """Persist the read-only rate-limit snapshot the runner's quota observer just read.

    Called under the profile lock by the observer itself, never with a new read. Best effort:
    returns False on any write failure and never raises, so the observer result is unaffected.
    """
    return _persist(profile_dir, result, "RUNNER_OBSERVATION")


def _persist(
    profile_dir: Path,
    result: CodexQuotaResult,
    origin: Literal["CHECK_LOGIN", "RUNNER_OBSERVATION"],
) -> bool:
    try:
        record = record_from_result(result, origin)
        if record is None:
            return False
        write_quota_observation(profile_dir, record)
    except (OSError, ValueError):
        return False
    return True


def write_quota_observation(profile_dir: Path, record: QuotaObservationRecord) -> None:
    """Replace the profile's stored observation atomically; the caller holds the profile lock."""
    data = record.model_dump_json().encode("utf-8")
    descriptor, temporary = tempfile.mkstemp(
        dir=profile_dir, prefix=".quota-observation.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, profile_dir / STORE_FILE_NAME)
        directory = os.open(profile_dir, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        with suppress(OSError):
            os.unlink(temporary)
        raise


def read_quota_observation(profile_dir: Path) -> QuotaObservationRecord | None:
    """The stored observation, None when none was ever recorded, or raise when it is unusable."""
    path = profile_dir / STORE_FILE_NAME
    try:
        status = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise QuotaObservationCorrupt from error
    if not stat.S_ISREG(status.st_mode) or status.st_size > _MAX_BYTES:
        raise QuotaObservationCorrupt
    try:
        return QuotaObservationRecord.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        raise QuotaObservationCorrupt from error


def freshness(observed_at: datetime | None, now: datetime | None = None) -> Freshness:
    """FRESH within the window, STALE after it, UNKNOWN without an observation or in the future."""
    if observed_at is None:
        return "UNKNOWN"
    age = (now if now is not None else datetime.now(UTC)) - observed_at
    if age < timedelta(0):
        return "UNKNOWN"
    return "FRESH" if age <= FRESHNESS_WINDOW else "STALE"


__all__ = [
    "FRESHNESS_WINDOW",
    "QuotaObservationCorrupt",
    "QuotaObservationRecord",
    "WindowUsage",
    "freshness",
    "observed_billing_of",
    "observed_version_of",
    "read_quota_observation",
    "record_check_observation",
    "record_from_result",
    "record_runner_observation",
    "write_quota_observation",
]
