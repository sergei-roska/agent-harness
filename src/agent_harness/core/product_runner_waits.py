"""Queryable quota-wait records of the PRODUCT runner (M2-03d3b).

The Task store has no field for a reset hint and no listing, so the runner keeps one small file
per waiting Task under `<state_root>/runner-quota-waits/`. The file is an index only: the Task
store stays authoritative (a waiting Task is one whose head says WAITING_FOR_QUOTA), and `run`
always takes a fresh observation, so a lost, stale or corrupt file never changes a decision. It
is written before the Task moves to WAITING_FOR_QUOTA, so a crash between the two leaves at worst
a stale file that `due_quota_waits` ignores. An unreadable file counts as due now: one extra
observation is the safe direction.
"""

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

_FORMAT = "agent-harness-product-runner-quota-wait-v1"
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_SUFFIX = ".json"


@dataclass(frozen=True)
class QuotaWait:
    """One waiting Task: the earliest reset hint seen, when to look again, and the back-off.

    `unknown_count` counts consecutive checks that found no eligible Agent and no usable future
    hint (an unknown observation); it grows the back-off and resets on a usable hint.
    """

    project_id: str
    task_id: str
    reset_hint: datetime | None
    next_check_at: datetime
    observed_at: datetime
    unknown_count: int = 0


def plan_next_check(
    now: datetime,
    hint: datetime | None,
    previous_unknown: int,
    settings: ProductRunnerSettings,
) -> tuple[datetime, int]:
    """Next check time and consecutive-unknown count.

    A hint in the future is checked `quota_check_delay_seconds` after it (a hint is never proof
    of availability). No hint, or a hint that has already passed while nobody was eligible, is an
    unknown observation: back off exponentially from `quota_backoff_seconds` up to the maximum.
    """
    if hint is not None and hint > now:
        return hint + timedelta(seconds=settings.quota_check_delay_seconds), 0
    count = previous_unknown + 1
    seconds = min(
        settings.quota_backoff_seconds * (2 ** min(count - 1, 20)),
        settings.quota_backoff_max_seconds,
    )
    return now + timedelta(seconds=seconds), count


class QuotaWaitRegistry:
    """Atomic one-file-per-Task store of `QuotaWait` records (single writer: the Task lock)."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory
        directory.mkdir(mode=0o700, exist_ok=True)

    def record(self, wait: QuotaWait) -> None:
        """Write the record atomically (temporary file, fsync, rename, directory fsync)."""
        target = self._path(wait.task_id)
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
        self._sync_directory()

    def get(self, task_id: str) -> QuotaWait | None:
        """The record, or None when absent or unreadable (a listed id with None is unreadable)."""
        path = self._path(task_id)
        try:
            return self._read(path)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def remove(self, task_id: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self._path(task_id))
        self._sync_directory()

    def task_ids(self) -> tuple[str, ...]:
        """Task ids that have a record file (sorted; temporary files are ignored)."""
        names = []
        for entry in self._directory.iterdir():
            if not entry.name.endswith(_SUFFIX):
                continue
            stem = entry.name[: -len(_SUFFIX)]
            if _NAME.fullmatch(stem):
                names.append(stem)
        return tuple(sorted(names))

    def _path(self, task_id: str) -> Path:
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

    def _sync_directory(self) -> None:
        descriptor = os.open(self._directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("text field is invalid")
    return value


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp is invalid")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(UTC)


__all__ = ["QuotaWait", "QuotaWaitRegistry", "plan_next_check"]
