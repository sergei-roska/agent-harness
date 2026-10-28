"""Existing per-Task business stores composed under a live fixture preparation."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from pydantic import BaseModel, ValidationError

from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationResult,
    PreparedFixtureTask,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.runtime import fixture_resources as _safety
from agent_harness.state.interfaces import UnsupportedStorageFormat
from agent_harness.state.sqlite_artifacts import _APPLICATION_ID as _ARTIFACTS_APP_ID
from agent_harness.state.sqlite_artifacts import _FORMAT_VERSION as _ARTIFACTS_VERSION
from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore
from agent_harness.state.sqlite_configuration import (
    _FORMAT_APPLICATION_ID as _CONFIGURATION_APP_ID,
)
from agent_harness.state.sqlite_configuration import (
    _FORMAT_VERSION as _CONFIGURATION_VERSION,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_execution import _APPLICATION_ID as _EXECUTION_APP_ID
from agent_harness.state.sqlite_execution import _FORMAT_VERSION as _EXECUTION_VERSION
from agent_harness.state.sqlite_execution import SQLiteExecutionStore
from agent_harness.state.sqlite_invocations import _APPLICATION_ID as _INVOCATIONS_APP_ID
from agent_harness.state.sqlite_invocations import _FORMAT_VERSION as _INVOCATIONS_VERSION
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
from agent_harness.state.sqlite_tasks import _APPLICATION_ID as _TASKS_APP_ID
from agent_harness.state.sqlite_tasks import _FORMAT_VERSION as _TASKS_VERSION
from agent_harness.state.sqlite_tasks import SQLiteTaskStore

_TIMEOUT = 0.05
_FORMATS: Mapping[str, tuple[int, int]] = MappingProxyType(
    {
        "configuration.sqlite": (_CONFIGURATION_APP_ID, _CONFIGURATION_VERSION),
        "execution.sqlite": (_EXECUTION_APP_ID, _EXECUTION_VERSION),
        "invocations.sqlite": (_INVOCATIONS_APP_ID, _INVOCATIONS_VERSION),
        "artifacts.sqlite": (_ARTIFACTS_APP_ID, _ARTIFACTS_VERSION),
        "tasks.sqlite": (_TASKS_APP_ID, _TASKS_VERSION),
    }
)
_ROOT = "."


class FixtureTaskResourceError(Exception):
    """Base error for existing fixture Task resource binding."""


class FixtureTaskResourceInvalidInput(FixtureTaskResourceError):
    """The opt-in, handle, preparation data, or platform is unsupported."""


class FixtureTaskResourceMissing(FixtureTaskResourceError):
    """A required preprovisioned Task database is absent."""


class FixtureTaskResourcePathError(FixtureTaskResourceError):
    """A Task root, database, or SQLite companion is unsafe."""


class FixtureTaskResourceConflict(FixtureTaskResourceError):
    """A retained Task root or database identity changed."""


def _require_platform() -> None:
    if sys.platform != "linux" or not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_CLOEXEC"):
        raise FixtureTaskResourceInvalidInput("supported local SQLite safety is unavailable")


def _normalized[Model: BaseModel](value: object, model: type[Model]) -> Model:
    if not isinstance(value, model):
        raise FixtureTaskResourceInvalidInput("preparation data is invalid")
    try:
        return model.model_validate_json(value.model_dump_json(warnings=False))
    except (ValidationError, TypeError, ValueError, AttributeError, OverflowError) as error:
        raise FixtureTaskResourceInvalidInput("preparation data is invalid") from error


def _require_live(prepared: PreparedFixtureTask) -> None:
    if prepared._closed:
        raise FixtureTaskResourceInvalidInput("preparation handle is closed")
    prepared.validate()


def _check_root(root: Path, expected: tuple[int, int] | None) -> tuple[int, int]:
    if not root.is_absolute():
        raise FixtureTaskResourcePathError("Task root metadata is unsafe")
    try:
        info = root.lstat()
    except FileNotFoundError as error:
        if expected is not None:
            raise FixtureTaskResourceConflict("Task root identity changed") from error
        raise FixtureTaskResourceMissing("Task root is missing") from error
    except (OSError, ValueError) as error:
        raise FixtureTaskResourcePathError("Task root cannot be checked safely") from error
    identity = _safety._identity(info)
    if expected is not None and identity != expected:
        raise FixtureTaskResourceConflict("Task root identity changed")
    try:
        canonical = root.resolve(strict=True) == root
    except FileNotFoundError as error:
        if expected is not None:
            raise FixtureTaskResourceConflict("Task root identity changed") from error
        raise FixtureTaskResourceMissing("Task root is missing") from error
    except (OSError, RuntimeError, ValueError) as error:
        raise FixtureTaskResourcePathError("Task root cannot be checked safely") from error
    if not canonical or not _safety._safe_mode(info, directory=True):
        raise FixtureTaskResourcePathError("Task root metadata is unsafe")
    return identity


def _check_file(path: Path, expected: tuple[int, int] | None) -> tuple[int, int]:
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        if expected is not None:
            raise FixtureTaskResourceConflict("Task database identity changed") from error
        raise FixtureTaskResourceMissing("required Task database is missing") from error
    except (OSError, ValueError) as error:
        raise FixtureTaskResourcePathError("Task database cannot be checked safely") from error
    identity = _safety._identity(info)
    if expected is not None and identity != expected:
        raise FixtureTaskResourceConflict("Task database identity changed")
    if not _safety._safe_mode(info, directory=False):
        raise FixtureTaskResourcePathError("Task database metadata is unsafe")
    return identity


def _check_companions(root: Path) -> None:
    for name in _FORMATS:
        for suffix in _safety._COMPANIONS:
            try:
                info = (root / f"{name}{suffix}").lstat()
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as error:
                raise FixtureTaskResourcePathError(
                    "SQLite companion cannot be checked safely"
                ) from error
            if not _safety._safe_mode(info, directory=False):
                raise FixtureTaskResourcePathError("SQLite companion metadata is unsafe")


def _check_header(path: Path, identity: tuple[int, int], fmt: tuple[int, int]) -> None:
    try:
        _safety._read_header(path, identity, fmt)
    except UnsupportedStorageFormat:
        raise
    except _safety.FixtureRuntimeResourceConflict as error:
        raise FixtureTaskResourceConflict("Task database identity changed") from error
    except _safety.FixtureRuntimeResourceError as error:
        raise FixtureTaskResourcePathError("Task database cannot be read safely") from error


def _check_all(
    root: Path, retained: Mapping[str, tuple[int, int]] | None
) -> dict[str, tuple[int, int]]:
    """Check the root, every file, every companion and every header, in that order."""
    found = {_ROOT: _check_root(root, None if retained is None else retained[_ROOT])}
    for name in _FORMATS:
        found[name] = _check_file(root / name, None if retained is None else retained[name])
    if len({found[name] for name in _FORMATS}) != len(_FORMATS):
        raise FixtureTaskResourcePathError("Task databases must have distinct identities")
    _check_companions(root)
    for name, fmt in _FORMATS.items():
        _check_header(root / name, found[name], fmt)
    return found


class FixtureTaskResources:
    """In-process references to the fixed, existing Task stores of one live preparation."""

    __slots__ = (
        "_prepared",
        "_root",
        "_identities",
        "_configuration",
        "_runs",
        "_invocations",
        "_content",
        "_tasks",
    )

    def __init__(
        self,
        prepared: PreparedFixtureTask,
        root: Path,
        identities: Mapping[str, tuple[int, int]],
        configuration: SQLiteConfigurationStore,
        runs: SQLiteExecutionStore,
        invocations: SQLiteProviderInvocationStore,
        content: SQLiteArtifactContentStore,
        tasks: SQLiteTaskStore,
    ) -> None:
        self._prepared = prepared
        self._root = root
        self._identities = dict(identities)
        self._configuration = configuration
        self._runs = runs
        self._invocations = invocations
        self._content = content
        self._tasks = tasks

    @property
    def state_directory(self) -> Path:
        _require_live(self._prepared)
        return self._root

    @property
    def configuration(self) -> SQLiteConfigurationStore:
        _require_live(self._prepared)
        return self._configuration

    @property
    def runs(self) -> SQLiteExecutionStore:
        _require_live(self._prepared)
        return self._runs

    @property
    def invocations(self) -> SQLiteProviderInvocationStore:
        _require_live(self._prepared)
        return self._invocations

    @property
    def content(self) -> SQLiteArtifactContentStore:
        _require_live(self._prepared)
        return self._content

    @property
    def tasks(self) -> SQLiteTaskStore:
        _require_live(self._prepared)
        return self._tasks

    def validate(self) -> None:
        _require_live(self._prepared)
        _check_all(self._root, self._identities)


def open_existing_fixture_task_resources(
    prepared: PreparedFixtureTask, *, fixture_test_only: bool = False
) -> FixtureTaskResources:
    """Bind the five fixed existing Task stores to a live preparation context."""
    if type(fixture_test_only) is not bool or fixture_test_only is not True:
        raise FixtureTaskResourceInvalidInput("fixture_test_only must be True")
    if type(prepared) is not PreparedFixtureTask:
        raise FixtureTaskResourceInvalidInput("preparation handle is invalid")
    result = _normalized(prepared.result, FixturePreparationResult)
    spec = _normalized(prepared.spec, FixtureTaskSpec)
    if (
        result.status != "CONFIGURATION_PREPARED"
        or result.receipt.scope != spec.scope
        or result.spec_sha256 != spec.digest
        or result.prepared_project_revision != spec.project.config_revision
        or result.snapshot_id != spec.snapshot.snapshot_id
    ):
        raise FixtureTaskResourceInvalidInput("preparation data is invalid")
    root = prepared.state_directory
    if not isinstance(root, Path):
        raise FixtureTaskResourceInvalidInput("preparation handle is invalid")
    _require_platform()
    _require_live(prepared)
    identities = _check_all(root, None)

    configuration = SQLiteConfigurationStore(root / "configuration.sqlite", timeout=_TIMEOUT)
    runs = SQLiteExecutionStore(root / "execution.sqlite", configuration, timeout=_TIMEOUT)
    invocations = SQLiteProviderInvocationStore(root / "invocations.sqlite", runs, timeout=_TIMEOUT)
    content = SQLiteArtifactContentStore(root / "artifacts.sqlite", timeout=_TIMEOUT)
    tasks = SQLiteTaskStore(
        root / "tasks.sqlite",
        configuration,
        runs,
        invocation_history=invocations,
        content_store=content,
        timeout=_TIMEOUT,
    )
    handle = FixtureTaskResources(
        prepared, root, identities, configuration, runs, invocations, content, tasks
    )
    handle.validate()
    return handle


__all__ = [
    "FixtureTaskResourceConflict",
    "FixtureTaskResourceError",
    "FixtureTaskResourceInvalidInput",
    "FixtureTaskResourceMissing",
    "FixtureTaskResourcePathError",
    "FixtureTaskResources",
    "open_existing_fixture_task_resources",
]
