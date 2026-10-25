"""Synchronous local facade over configuration and EMPTY_OWNER_ONLY control."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.runtime.empty_owner import (
    EmptyOwnerCommandResult,
    EmptyOwnerController,
    EmptyOwnerInspection,
    EmptyOwnerPathError,
    _validate_root,
)
from agent_harness.state.interfaces import SaveResult
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore


class LocalControlServiceError(Exception):
    """Base class for local service input and path failures."""


class LocalControlServiceInvalidInput(LocalControlServiceError):
    """An explicit service argument does not satisfy its contract."""


class LocalControlServicePathError(LocalControlServiceError):
    """The explicit local state root or fixed configuration path is unsafe."""


_ID = TypeAdapter(OpaqueId)
_CONFIG_TIMEOUT = 0.05
_CONFIG_FILENAME = "configuration.sqlite"


class LocalControlService:
    """Explicit, lazy facade over independent local configuration and Runtime stores."""

    def __init__(self, state_root: Path, runtime_id: str) -> None:
        if not isinstance(state_root, Path):
            raise LocalControlServiceInvalidInput("state_root must be a pathlib.Path")
        _validate_state_root(state_root)
        self._root = state_root
        self._root_identity = _root_identity(state_root)
        self._runtime_id = _validate_id(runtime_id, "runtime_id is invalid")
        self._configuration: SQLiteConfigurationStore | None = None
        self._runtime: EmptyOwnerController | None = None

    def save_project_revision(
        self, project: ProjectDefinition, expected_previous_revision: int | None
    ) -> SaveResult:
        self._ensure_root()
        valid_project = _revalidate_model(ProjectDefinition, project, "project is invalid")
        _validate_optional_revision(expected_previous_revision)
        return self._configuration_store().save_project_revision(
            valid_project, expected_previous_revision
        )

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None:
        self._ensure_root()
        valid_project_id = _validate_id(project_id, "project_id is invalid")
        _validate_revision(revision)
        return self._configuration_store().get_project_revision(valid_project_id, revision)

    def get_latest_project(self, project_id: str) -> ProjectDefinition | None:
        self._ensure_root()
        valid_project_id = _validate_id(project_id, "project_id is invalid")
        return self._configuration_store().get_latest_project(valid_project_id)

    def save_snapshot(self, snapshot: ConfigurationSnapshot) -> SaveResult:
        self._ensure_root()
        valid_snapshot = _revalidate_model(ConfigurationSnapshot, snapshot, "snapshot is invalid")
        return self._configuration_store().save_snapshot(valid_snapshot)

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None:
        self._ensure_root()
        valid_project_id = _validate_id(project_id, "project_id is invalid")
        valid_snapshot_id = _validate_id(snapshot_id, "snapshot_id is invalid")
        return self._configuration_store().get_snapshot(valid_project_id, valid_snapshot_id)

    def runtime_start(self, command: RuntimeCommand) -> EmptyOwnerCommandResult:
        valid_command = self._runtime_command(command, "START")
        return self._runtime_controller().start(valid_command)

    def runtime_stop(self, command: RuntimeCommand) -> EmptyOwnerCommandResult:
        valid_command = self._runtime_command(command, "STOP")
        return self._runtime_controller().stop(valid_command)

    def runtime_inspect(self) -> EmptyOwnerInspection:
        self._ensure_root()
        return self._runtime_controller().inspect()

    def _runtime_command(self, command: RuntimeCommand, operation: str) -> RuntimeCommand:
        self._ensure_root()
        valid_command = _revalidate_model(RuntimeCommand, command, "Runtime command is invalid")
        if valid_command.operation != operation or valid_command.runtime_id != self._runtime_id:
            raise LocalControlServiceInvalidInput(
                "Runtime command operation or identity does not match"
            )
        return valid_command

    def _configuration_store(self) -> SQLiteConfigurationStore:
        self._ensure_root()
        path = self._configuration_path()
        _provision_or_validate_configuration_file(path)
        if self._configuration is None:
            self._configuration = SQLiteConfigurationStore(path, timeout=_CONFIG_TIMEOUT)
        return self._configuration

    def _runtime_controller(self) -> EmptyOwnerController:
        self._ensure_root()
        if self._runtime is None:
            try:
                self._runtime = EmptyOwnerController(self._root, self._runtime_id)
            except EmptyOwnerPathError as error:
                raise LocalControlServicePathError("state_root is unavailable") from error
        return self._runtime

    def _configuration_path(self) -> Path:
        return self._root / _CONFIG_FILENAME

    def _ensure_root(self) -> None:
        _validate_state_root(self._root)
        current = _root_identity(self._root)
        if current != self._root_identity:
            raise LocalControlServicePathError("state_root identity changed after service creation")


def _validate_state_root(root: Path) -> None:
    try:
        _validate_root(root)
    except (OSError, RuntimeError, EmptyOwnerPathError) as error:
        raise LocalControlServicePathError("state_root is unavailable or unsafe") from error


def _root_identity(root: Path) -> tuple[int, int]:
    try:
        info = root.stat()
    except OSError as error:
        raise LocalControlServicePathError("state_root is unavailable") from error
    return info.st_dev, info.st_ino


def _validate_id(value: object, message: str) -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError) as error:
        raise LocalControlServiceInvalidInput(message) from error


def _validate_revision(value: object) -> int:
    if type(value) is not int or value < 1:
        raise LocalControlServiceInvalidInput("revision must be a positive integer")
    return value


def _validate_optional_revision(value: object) -> int | None:
    if value is None:
        return None
    return _validate_revision(value)


def _revalidate_model[ModelT: (ProjectDefinition, ConfigurationSnapshot, RuntimeCommand)](
    model_type: type[ModelT], value: object, message: str
) -> ModelT:
    if not isinstance(value, model_type):
        raise LocalControlServiceInvalidInput(message)
    try:
        data = value.model_dump(mode="python", warnings=False)
        return model_type.model_validate(data)
    except Exception as error:
        raise LocalControlServiceInvalidInput(message) from error


def _provision_or_validate_configuration_file(path: Path) -> None:
    try:
        path.lstat()
    except FileNotFoundError:
        _create_configuration_file(path)
    except OSError as error:
        raise LocalControlServicePathError("configuration file is unavailable") from error
    _validate_configuration_file(path)


def _create_configuration_file(path: Path) -> None:
    required_flags = ("O_CREAT", "O_EXCL", "O_RDWR", "O_CLOEXEC", "O_NOFOLLOW")
    if any(not hasattr(os, name) for name in required_flags):
        raise LocalControlServicePathError("safe configuration file creation is unsupported")
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    descriptor: int | None = None
    try:
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            _validate_configuration_file(path)
            return
    except OSError as error:
        raise LocalControlServicePathError("configuration file could not be provisioned") from error
    finally:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError as error:
                raise LocalControlServicePathError(
                    "configuration file could not be closed"
                ) from error
    _validate_configuration_file(path)


def _validate_configuration_file(path: Path) -> None:
    try:
        info = path.lstat()
    except OSError as error:
        raise LocalControlServicePathError("configuration file is unavailable") from error
    if not stat.S_ISREG(info.st_mode):
        raise LocalControlServicePathError("configuration path must be a regular file")
    if info.st_uid != os.getuid():
        raise LocalControlServicePathError("configuration file ownership is unsafe")
    if info.st_mode & 0o022:
        raise LocalControlServicePathError("configuration file permissions are unsafe")


__all__ = [
    "LocalControlService",
    "LocalControlServiceError",
    "LocalControlServiceInvalidInput",
    "LocalControlServicePathError",
]
