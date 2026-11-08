"""Project-qualified quota-wait records of the PRODUCT runner."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_harness.core.product_runner_types import ProductRunnerSettings
from agent_harness.state import TaskKey, TaskPageCursor

_FORMAT = "agent-harness-product-runner-quota-wait-v1"
_RETRY_FORMAT = "agent-harness-product-runner-quota-observation-retry-v1"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_SUFFIX = ".json"


@dataclass(frozen=True)
class QuotaWait:
    """One waiting Task: the earliest reset hint, next check time, and back-off."""

    project_id: str
    task_id: str
    reset_hint: datetime | None
    next_check_at: datetime
    observed_at: datetime
    unknown_count: int = 0


@dataclass(frozen=True)
class QuotaWaitPage:
    """One bounded reconciliation page and its TaskStore traversal cursor."""

    task_keys: tuple[TaskKey, ...]
    next_cursor: TaskPageCursor | None


@dataclass(frozen=True)
class QuotaObservationRetry:
    """A failed quota observation retry schedule, separate from confirmed exhaustion."""

    project_id: str
    task_id: str
    failed_at: datetime
    failure_count: int
    next_retry_at: datetime


def plan_next_check(
    now: datetime,
    hint: datetime | None,
    previous_unknown: int,
    settings: ProductRunnerSettings,
) -> tuple[datetime, int]:
    """Compute the next check time; a reset hint is never proof of availability."""
    if hint is not None and hint > now:
        return hint + timedelta(seconds=settings.quota_check_delay_seconds), 0
    count = previous_unknown + 1
    seconds = min(
        settings.quota_backoff_seconds * (2 ** min(count - 1, 20)),
        settings.quota_backoff_max_seconds,
    )
    return now + timedelta(seconds=seconds), count


class QuotaWaitRegistry:
    """Atomic wait index with a read-only identity-checked legacy fallback."""

    def __init__(self, directory: Path, *, existing_only: bool = False) -> None:
        if type(existing_only) is not bool:
            raise ValueError("existing_only must be a bool")
        self._directory = directory
        if existing_only:
            _require_existing_private_directory(directory)
        else:
            directory.mkdir(mode=0o700, exist_ok=True)

    def record(self, wait: QuotaWait) -> None:
        TaskKey(project_id=wait.project_id, task_id=wait.task_id)
        target = self._path(wait.project_id, wait.task_id)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "format": _FORMAT,
                "project_id": wait.project_id,
                "task_id": wait.task_id,
                "reset_hint": None if wait.reset_hint is None else wait.reset_hint.isoformat(),
                "next_check_at": wait.next_check_at.isoformat(),
                "observed_at": wait.observed_at.isoformat(),
                "unknown_count": wait.unknown_count,
            },
            ensure_ascii=True,
            sort_keys=True,
        ).encode("ascii")
        temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
        self._sync_directory(target.parent)
        self._remove_matching_legacy(wait.project_id, wait.task_id)

    def get(self, project_id: str, task_id: str) -> QuotaWait | None:
        """Return a matching qualified record or matching legacy record, else None.

        A qualified entry is authoritative when present, even if unreadable. Legacy data is
        considered only when the qualified path is absent, and is never modified by this read.
        """
        TaskKey(project_id=project_id, task_id=task_id)
        qualified = self._path(project_id, task_id)
        try:
            wait = self._read(qualified)
        except FileNotFoundError:
            wait = None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        else:
            return wait if wait is not None and _matches(wait, project_id, task_id) else None
        legacy = self._legacy_path(task_id)
        try:
            wait = self._read(legacy)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return wait if wait is not None and _matches(wait, project_id, task_id) else None

    def remove(self, project_id: str, task_id: str) -> None:
        TaskKey(project_id=project_id, task_id=task_id)
        qualified = self._path(project_id, task_id)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(qualified)
        if qualified.parent.is_dir():
            self._sync_directory(qualified.parent)
        self._remove_matching_legacy(project_id, task_id)

    def _remove_matching_legacy(self, project_id: str, task_id: str) -> None:
        legacy = self._legacy_path(task_id)
        try:
            wait = self._read(legacy)
        except (OSError, ValueError, KeyError, TypeError):
            return
        if _matches(wait, project_id, task_id):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(legacy)
            self._sync_directory(self._directory)

    def _path(self, project_id: str, task_id: str) -> Path:
        if not _NAME.fullmatch(project_id) or not _NAME.fullmatch(task_id):
            raise ValueError("Task identity is not usable as a record name")
        return self._directory / "projects" / project_id / f"{task_id}{_SUFFIX}"

    def _legacy_path(self, task_id: str) -> Path:
        if not _NAME.fullmatch(task_id):
            raise ValueError("task id is not usable as a record name")
        return self._directory / f"{task_id}{_SUFFIX}"

    def _read(self, path: Path) -> QuotaWait:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("record is not a regular file")
            raw = os.read(descriptor, 65536)
        finally:
            os.close(descriptor)
        data = json.loads(raw.decode("ascii"))
        if not isinstance(data, dict) or data["format"] != _FORMAT:
            raise ValueError("record format is not supported")
        count = data["unknown_count"]
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValueError("unknown_count is invalid")
        hint = data["reset_hint"]
        return QuotaWait(
            project_id=_text(data["project_id"]),
            task_id=_text(data["task_id"]),
            reset_hint=None if hint is None else _timestamp(hint),
            next_check_at=_timestamp(data["next_check_at"]),
            observed_at=_timestamp(data["observed_at"]),
            unknown_count=count,
        )

    @staticmethod
    def _sync_directory(directory: Path) -> None:
        descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


class QuotaObservationRetryRegistry:
    """Atomic Project/Task-scoped retry schedules for failed quota observations."""

    def __init__(self, directory: Path, *, existing_only: bool = False) -> None:
        if type(existing_only) is not bool:
            raise ValueError("existing_only must be a bool")
        self._directory = directory
        if existing_only:
            _require_existing_private_directory(directory)
        else:
            directory.mkdir(mode=0o700, exist_ok=True)

    def get(self, project_id: str, task_id: str) -> QuotaObservationRetry | None:
        TaskKey(project_id=project_id, task_id=task_id)
        path = self._path(project_id, task_id)
        try:
            return self._read(path, project_id, task_id)
        except FileNotFoundError:
            return None

    def record_failure(
        self,
        project_id: str,
        task_id: str,
        failed_at: datetime,
        settings: ProductRunnerSettings,
    ) -> QuotaObservationRetry:
        TaskKey(project_id=project_id, task_id=task_id)
        _aware_utc(failed_at)
        previous = self.get(project_id, task_id)
        count = 1 if previous is None else previous.failure_count + 1
        retry_base = (
            failed_at.astimezone(UTC)
            if previous is None
            else max(failed_at.astimezone(UTC), previous.next_retry_at)
        )
        seconds = min(
            settings.quota_backoff_seconds * (2 ** min(count - 1, 20)),
            settings.quota_backoff_max_seconds,
        )
        retry = QuotaObservationRetry(
            project_id=project_id,
            task_id=task_id,
            failed_at=failed_at.astimezone(UTC),
            failure_count=count,
            next_retry_at=retry_base + timedelta(seconds=seconds),
        )
        target = self._path(project_id, task_id)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "format": _RETRY_FORMAT,
                "project_id": retry.project_id,
                "task_id": retry.task_id,
                "failed_at": retry.failed_at.isoformat(),
                "failure_count": retry.failure_count,
                "next_retry_at": retry.next_retry_at.isoformat(),
            },
            ensure_ascii=True,
            sort_keys=True,
        ).encode("ascii")
        temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise
        QuotaWaitRegistry._sync_directory(target.parent)
        return retry

    def remove(self, project_id: str, task_id: str) -> None:
        TaskKey(project_id=project_id, task_id=task_id)
        target = self._path(project_id, task_id)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(target)
        if target.parent.is_dir():
            QuotaWaitRegistry._sync_directory(target.parent)

    def _path(self, project_id: str, task_id: str) -> Path:
        if not _NAME.fullmatch(project_id) or not _NAME.fullmatch(task_id):
            raise ValueError("Task identity is not usable as a record name")
        return self._directory / "projects" / project_id / f"{task_id}{_SUFFIX}"

    def _read(self, path: Path, project_id: str, task_id: str) -> QuotaObservationRetry:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError("record is not a regular file")
            raw = os.read(descriptor, 65536)
        finally:
            os.close(descriptor)
        data = json.loads(raw.decode("ascii"))
        if not isinstance(data, dict) or data["format"] != _RETRY_FORMAT:
            raise ValueError("observation retry record format is invalid")
        count = data["failure_count"]
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError("observation retry failure count is invalid")
        retry = QuotaObservationRetry(
            project_id=_text(data["project_id"]),
            task_id=_text(data["task_id"]),
            failed_at=_timestamp(data["failed_at"]),
            failure_count=count,
            next_retry_at=_timestamp(data["next_retry_at"]),
        )
        if (
            retry.project_id != project_id
            or retry.task_id != task_id
            or retry.next_retry_at <= retry.failed_at
        ):
            raise ValueError("observation retry record identity or schedule is invalid")
        return retry


def _require_existing_private_directory(path: Path) -> None:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise ValueError("a required Product Runtime directory is unavailable") from error
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise ValueError("a required Product Runtime directory is unsafe")


def _matches(wait: QuotaWait, project_id: str, task_id: str) -> bool:
    return wait.project_id == project_id and wait.task_id == task_id


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("text field is invalid")
    return value


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp is invalid")
    parsed = datetime.fromisoformat(value)
    try:
        if parsed.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return parsed.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("timestamp is outside the supported UTC range") from error


def _aware_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


__all__ = [
    "QuotaObservationRetry",
    "QuotaObservationRetryRegistry",
    "QuotaWait",
    "QuotaWaitPage",
    "QuotaWaitRegistry",
    "plan_next_check",
]
