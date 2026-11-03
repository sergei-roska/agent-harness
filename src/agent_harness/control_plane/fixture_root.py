"""Startup-only provisioning and validation of the explicit fixture Runtime root.

An absent root is created as an owned 0700 directory holding every fixed fixture store. An existing
root is only validated: it is never repaired, chmodded or completed. All failures carry fixed
messages without paths.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Final

from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResourceConflict,
    FixtureRuntimeResourceError,
    FixtureRuntimeResourceMissing,
    FixtureRuntimeResourcePathError,
    FixtureRuntimeResources,
    open_fixture_runtime_resources,
)
from agent_harness.state.interfaces import (
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

FIXTURE_RUNTIME_ID: Final = "runtime.fixture"


class FixtureRootError(Exception):
    """The fixture root cannot be provisioned or is not a valid fixture Runtime root."""


def provision_or_validate_fixture_root(root: Path) -> FixtureRuntimeResources:
    """Create an absent root with every fixed store, or validate an existing one; then open it."""
    if not isinstance(root, Path) or not root.is_absolute():
        raise FixtureRootError("the fixture root must be an absolute path")
    try:
        existing = _lstat_or_none(root)
    except OSError as error:
        raise FixtureRootError("the fixture root cannot be inspected") from error
    if existing is None:
        _provision(root)
    return _open(root)


def _lstat_or_none(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _provision(root: Path) -> None:
    if root.name in ("", ".", ".."):
        raise FixtureRootError("the fixture root path is invalid")
    parent = root.parent
    try:
        parent_info = parent.lstat()
        canonical = parent.resolve(strict=True) == parent
    except (OSError, RuntimeError) as error:
        raise FixtureRootError("the parent of the fixture root is unavailable") from error
    if (
        not canonical
        or stat.S_ISLNK(parent_info.st_mode)
        or not stat.S_ISDIR(parent_info.st_mode)
        or parent_info.st_uid != os.getuid()
        or parent_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        raise FixtureRootError("the parent of the fixture root is unsafe")
    try:
        os.mkdir(root, 0o700)
    except OSError as error:
        raise FixtureRootError("the fixture root could not be created") from error
    try:
        info = root.lstat()
    except OSError as error:
        raise FixtureRootError("the fixture root could not be created") from error
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    ):
        raise FixtureRootError("the fixture root was created with unsafe metadata")
    try:
        SQLiteRuntimeControlStore(
            root / "runtime-control.sqlite", FIXTURE_RUNTIME_ID, mode="FIXTURE_DISPATCH"
        )
        SQLiteConfigurationStore(root / "configuration.sqlite")
        SQLiteFixtureSubmissionStore(root / "submissions.sqlite", FIXTURE_RUNTIME_ID)
        SQLiteFixtureDispatchIntentStore(root / "dispatch-intents.sqlite", FIXTURE_RUNTIME_ID)
        SQLiteFixtureDispatchObservationStore(
            root / "dispatch-observations.sqlite", FIXTURE_RUNTIME_ID
        )
        SQLiteFixtureCancellationStore(root / "cancellations.sqlite", FIXTURE_RUNTIME_ID)
    except (StorageError, OSError, ValueError) as error:
        raise FixtureRootError(
            "the fixture root could not be provisioned; remove it before retrying"
        ) from error


def _open(root: Path) -> FixtureRuntimeResources:
    try:
        return open_fixture_runtime_resources(root, FIXTURE_RUNTIME_ID, fixture_test_only=True)
    except FixtureRuntimeResourceMissing as error:
        raise FixtureRootError(
            "the fixture root is missing a required store or directory"
        ) from error
    except FixtureRuntimeResourcePathError as error:
        raise FixtureRootError("the fixture root or one of its stores is unsafe") from error
    except FixtureRuntimeResourceConflict as error:
        raise FixtureRootError("the fixture root changed while it was being opened") from error
    except FixtureRuntimeResourceError as error:
        raise FixtureRootError("the fixture root is not a valid fixture Runtime root") from error
    except UnsupportedStorageFormat as error:
        raise FixtureRootError("a fixture store has an unsupported format") from error
    except StorageCorruptionError as error:
        raise FixtureRootError("a fixture store is corrupt") from error
    except StorageUnavailable as error:
        raise FixtureRootError("a fixture store is busy") from error
    except (StorageError, OSError, ValueError) as error:
        raise FixtureRootError("the fixture root could not be opened") from error


__all__ = ["FIXTURE_RUNTIME_ID", "FixtureRootError", "provision_or_validate_fixture_root"]
