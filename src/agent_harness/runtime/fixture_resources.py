"""Fixed, existing SQLite resources for explicitly opted-in fixture work."""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.control_plane.fixture_dispatch_binding import FixtureDispatchBinder
from agent_harness.control_plane.fixture_preparation import FixtureTaskPreparer
from agent_harness.state.interfaces import UnsupportedStorageFormat
from agent_harness.state.sqlite_cancellations import _APP_ID as _CANCELLATIONS_APP_ID
from agent_harness.state.sqlite_cancellations import _VERSION as _CANCELLATIONS_VERSION
from agent_harness.state.sqlite_cancellations import SQLiteFixtureCancellationStore
from agent_harness.state.sqlite_configuration import (
    _FORMAT_APPLICATION_ID,
    _FORMAT_VERSION,
    SQLiteConfigurationStore,
)
from agent_harness.state.sqlite_dispatch_intents import _APP_ID as _INTENTS_APP_ID
from agent_harness.state.sqlite_dispatch_intents import _VERSION as _INTENTS_VERSION
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_dispatch_observations import _APP_ID as _OBSERVATIONS_APP_ID
from agent_harness.state.sqlite_dispatch_observations import _VERSION as _OBSERVATIONS_VERSION
from agent_harness.state.sqlite_dispatch_observations import (
    SQLiteFixtureDispatchObservationStore,
)
from agent_harness.state.sqlite_runtime_control import _APPLICATION_ID as _CONTROL_APP_ID
from agent_harness.state.sqlite_runtime_control import _VERSION as _CONTROL_VERSION
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_submissions import _APP_ID as _SUBMISSIONS_APP_ID
from agent_harness.state.sqlite_submissions import _VERSION as _SUBMISSIONS_VERSION
from agent_harness.state.sqlite_submissions import SQLiteFixtureSubmissionStore

_ID = TypeAdapter(OpaqueId)
_SQLITE_MAGIC = b"SQLite format 3\x00"
_HEADER_SIZE = 100
_COMPANIONS = ("-journal", "-wal", "-shm")
_FORMATS: Mapping[str, tuple[int, int]] = MappingProxyType(
    {
        "configuration.sqlite": (_FORMAT_APPLICATION_ID, _FORMAT_VERSION),
        "runtime-control.sqlite": (_CONTROL_APP_ID, _CONTROL_VERSION),
        "submissions.sqlite": (_SUBMISSIONS_APP_ID, _SUBMISSIONS_VERSION),
        "dispatch-intents.sqlite": (_INTENTS_APP_ID, _INTENTS_VERSION),
        "dispatch-observations.sqlite": (_OBSERVATIONS_APP_ID, _OBSERVATIONS_VERSION),
        "cancellations.sqlite": (_CANCELLATIONS_APP_ID, _CANCELLATIONS_VERSION),
    }
)


class FixtureRuntimeResourceError(Exception):
    """Base error for fixed fixture Runtime resource binding."""


class FixtureRuntimeResourceInvalidInput(FixtureRuntimeResourceError):
    """The opt-in, root, Runtime ID, or platform is unsupported."""


class FixtureRuntimeResourceMissing(FixtureRuntimeResourceError):
    """A required preprovisioned database is absent."""


class FixtureRuntimeResourcePathError(FixtureRuntimeResourceError):
    """A root, database, or SQLite companion is unsafe."""


class FixtureRuntimeResourceConflict(FixtureRuntimeResourceError):
    """A retained root or database identity changed."""


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _safe_mode(info: os.stat_result, *, directory: bool) -> bool:
    expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    return (
        expected
        and info.st_uid == os.getuid()
        and info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) == 0
        and (directory or info.st_nlink == 1)
    )


def _require_platform() -> None:
    if not sys_platform_linux() or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_CLOEXEC"):
        raise FixtureRuntimeResourceInvalidInput("supported local SQLite safety is unavailable")


def sys_platform_linux() -> bool:
    return sys.platform == "linux"


def _check_root(root: Path, expected: tuple[int, int] | None) -> tuple[int, int]:
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root:
            raise FixtureRuntimeResourcePathError("state root is not canonical")
        info = root.lstat()
    except FileNotFoundError as error:
        if expected is not None:
            raise FixtureRuntimeResourceConflict("state root identity changed") from error
        raise FixtureRuntimeResourceMissing("state root is missing") from error
    except FixtureRuntimeResourceError:
        raise
    except (OSError, RuntimeError, ValueError) as error:
        raise FixtureRuntimeResourcePathError("state root cannot be checked safely") from error
    identity = _identity(info)
    if not _safe_mode(info, directory=True):
        raise FixtureRuntimeResourcePathError("state root metadata is unsafe")
    if expected is not None and identity != expected:
        raise FixtureRuntimeResourceConflict("state root identity changed")
    return identity


def _check_named_file(
    path: Path,
    expected: tuple[int, int] | None,
    *,
    missing_is_error: bool,
) -> tuple[int, int]:
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        if missing_is_error:
            raise FixtureRuntimeResourceMissing("required database is missing") from error
        if expected is not None:
            raise FixtureRuntimeResourceConflict("database identity changed") from error
        raise FixtureRuntimeResourcePathError("SQLite companion is missing") from error
    except OSError as error:
        raise FixtureRuntimeResourcePathError(
            "database metadata cannot be checked safely"
        ) from error
    identity = _identity(info)
    if not _safe_mode(info, directory=False):
        raise FixtureRuntimeResourcePathError("database metadata is unsafe")
    if expected is not None and identity != expected:
        raise FixtureRuntimeResourceConflict("database identity changed")
    return identity


def _check_companions(root: Path) -> None:
    for database in _FORMATS:
        for suffix in _COMPANIONS:
            path = root / f"{database}{suffix}"
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            except OSError as error:
                raise FixtureRuntimeResourcePathError(
                    "SQLite companion metadata cannot be checked safely"
                ) from error
            if not _safe_mode(info, directory=False):
                raise FixtureRuntimeResourcePathError("SQLite companion metadata is unsafe")


def _read_header(
    path: Path,
    expected_identity: tuple[int, int],
    expected_format: tuple[int, int],
) -> None:
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    descriptor: int | None = None
    try:
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        named = path.lstat()
        if (
            _identity(opened) != expected_identity
            or _identity(named) != expected_identity
            or not _safe_mode(opened, directory=False)
            or not _safe_mode(named, directory=False)
        ):
            raise FixtureRuntimeResourceConflict("database identity changed during open")
        header = bytearray()
        while len(header) < _HEADER_SIZE:
            chunk = os.read(descriptor, _HEADER_SIZE - len(header))
            if not chunk:
                break
            header.extend(chunk)
    except FixtureRuntimeResourceError:
        raise
    except FileNotFoundError as error:
        raise FixtureRuntimeResourceConflict("database disappeared during open") from error
    except OSError as error:
        raise FixtureRuntimeResourcePathError("database cannot be opened safely") from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError as error:
                raise FixtureRuntimeResourcePathError(
                    "database descriptor could not be closed"
                ) from error
    try:
        _check_named_file(path, expected_identity, missing_is_error=False)
    except FixtureRuntimeResourceError:
        raise
    except OSError as error:
        raise FixtureRuntimeResourceConflict("database identity changed during read") from error
    if (
        len(header) != _HEADER_SIZE
        or bytes(header[:16]) != _SQLITE_MAGIC
        or int.from_bytes(header[60:64], "big") != expected_format[1]
        or int.from_bytes(header[68:72], "big") != expected_format[0]
    ):
        raise UnsupportedStorageFormat("database format identity or version is unsupported")


class FixtureRuntimeResources:
    """In-process references to the fixed, preprovisioned fixture databases."""

    __slots__ = (
        "_state_root",
        "_runtime_id",
        "_identities",
        "_configuration",
        "_control",
        "_submissions",
        "_intents",
        "_observations",
        "_cancellations",
        "_preparer",
        "_binder",
    )

    def __init__(
        self,
        state_root: Path,
        runtime_id: str,
        identities: Mapping[str, tuple[int, int]],
        configuration: SQLiteConfigurationStore,
        control: SQLiteRuntimeControlStore,
        submissions: SQLiteFixtureSubmissionStore,
        intents: SQLiteFixtureDispatchIntentStore,
        observations: SQLiteFixtureDispatchObservationStore,
        cancellations: SQLiteFixtureCancellationStore,
        preparer: FixtureTaskPreparer,
        binder: FixtureDispatchBinder,
    ) -> None:
        self._state_root = state_root
        self._runtime_id = runtime_id
        self._identities = dict(identities)
        self._configuration = configuration
        self._control = control
        self._submissions = submissions
        self._intents = intents
        self._observations = observations
        self._cancellations = cancellations
        self._preparer = preparer
        self._binder = binder

    @property
    def state_root(self) -> Path:
        return self._state_root

    @property
    def runtime_id(self) -> str:
        return self._runtime_id

    @property
    def configuration(self) -> SQLiteConfigurationStore:
        return self._configuration

    @property
    def control(self) -> SQLiteRuntimeControlStore:
        return self._control

    @property
    def submissions(self) -> SQLiteFixtureSubmissionStore:
        return self._submissions

    @property
    def intents(self) -> SQLiteFixtureDispatchIntentStore:
        return self._intents

    @property
    def observations(self) -> SQLiteFixtureDispatchObservationStore:
        return self._observations

    @property
    def cancellations(self) -> SQLiteFixtureCancellationStore:
        return self._cancellations

    @property
    def preparer(self) -> FixtureTaskPreparer:
        return self._preparer

    @property
    def binder(self) -> FixtureDispatchBinder:
        return self._binder

    def validate(self) -> None:
        _validate_resources(self._state_root, self._runtime_id, self._identities, self._control)


def _preflight(root: Path) -> dict[str, tuple[int, int]]:
    identities: dict[str, tuple[int, int]] = {}
    for name in _FORMATS:
        identities[name] = _check_named_file(root / name, None, missing_is_error=True)
    if len(set(identities.values())) != len(identities):
        raise FixtureRuntimeResourcePathError("database files must have distinct identities")
    _check_companions(root)
    for name, format_identity in _FORMATS.items():
        _read_header(root / name, identities[name], format_identity)
    return identities


def _check_pinned_identities(root: Path, identities: Mapping[str, tuple[int, int]]) -> None:
    _check_root(root, identities["."])
    for name in _FORMATS:
        _check_named_file(root / name, identities[name], missing_is_error=False)


def _validate_resources(
    root: Path,
    runtime_id: str,
    identities: Mapping[str, tuple[int, int]],
    control: SQLiteRuntimeControlStore,
) -> None:
    root_identity = identities["."]
    _check_root(root, root_identity)
    for name, format_identity in _FORMATS.items():
        identity = _check_named_file(root / name, identities[name], missing_is_error=False)
        _read_header(root / name, identity, format_identity)
    _check_companions(root)
    if control.mode != "FIXTURE_DISPATCH":
        raise FixtureRuntimeResourceConflict("Runtime control mode changed")
    if control.get_head().runtime_id != runtime_id:
        raise FixtureRuntimeResourceConflict("Runtime control identity changed")


def open_fixture_runtime_resources(
    state_root: Path, runtime_id: str, *, fixture_test_only: bool = False
) -> FixtureRuntimeResources:
    """Open exact existing fixture resources after a strict explicit opt-in."""
    if type(fixture_test_only) is not bool or fixture_test_only is not True:
        raise FixtureRuntimeResourceInvalidInput("fixture_test_only must be True")
    if not isinstance(state_root, Path):
        raise FixtureRuntimeResourceInvalidInput("state_root must be a pathlib.Path")
    try:
        runtime_id = _ID.validate_python(runtime_id)
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureRuntimeResourceInvalidInput("runtime_id is invalid") from error
    _require_platform()
    root_identity = _check_root(state_root, None)
    identities = _preflight(state_root)
    identities["."] = root_identity

    control = SQLiteRuntimeControlStore(
        state_root / "runtime-control.sqlite",
        runtime_id,
        mode="FIXTURE_DISPATCH",
        timeout=0.05,
    )
    _check_pinned_identities(state_root, identities)
    configuration = SQLiteConfigurationStore(state_root / "configuration.sqlite", timeout=0.05)
    _check_pinned_identities(state_root, identities)
    submissions = SQLiteFixtureSubmissionStore(
        state_root / "submissions.sqlite", runtime_id, timeout=0.05
    )
    _check_pinned_identities(state_root, identities)
    intents = SQLiteFixtureDispatchIntentStore(
        state_root / "dispatch-intents.sqlite", runtime_id, timeout=0.05
    )
    _check_pinned_identities(state_root, identities)
    observations = SQLiteFixtureDispatchObservationStore(
        state_root / "dispatch-observations.sqlite", runtime_id, timeout=0.05
    )
    _check_pinned_identities(state_root, identities)
    cancellations = SQLiteFixtureCancellationStore(
        state_root / "cancellations.sqlite", runtime_id, timeout=0.05
    )
    _check_pinned_identities(state_root, identities)
    preparer = FixtureTaskPreparer(state_root, runtime_id, configuration)
    binder = FixtureDispatchBinder(preparer, control, intents)
    handle = FixtureRuntimeResources(
        state_root,
        runtime_id,
        identities,
        configuration,
        control,
        submissions,
        intents,
        observations,
        cancellations,
        preparer,
        binder,
    )
    _validate_resources(state_root, runtime_id, identities, control)
    return handle
