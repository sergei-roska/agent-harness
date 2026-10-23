"""Provider-neutral interfaces and errors for configuration persistence."""

from enum import Enum
from typing import Protocol

from agent_harness.contracts import ConfigurationSnapshot, ProjectDefinition


class StorageError(Exception):
    """Base class for portable persistence failures."""


class StorageCorruptionError(StorageError):
    """Stored rows, references, or schema are malformed or inconsistent."""


class UnsupportedStorageFormat(StorageError):
    """The database belongs to another format or an unsupported version."""


class StorageUnavailable(StorageError):
    """The database could not be used within its configured wait bound."""


class ProjectRevisionConflict(StorageError):
    """A revision key or expected project head conflicts with stored state."""


class SnapshotConflict(StorageError):
    """A snapshot key already exists with different immutable content."""


class ProjectRevisionMissing(StorageError):
    """A snapshot refers to a project revision that is not stored."""


class SaveResult(Enum):
    CREATED = "created"
    UNCHANGED = "unchanged"


class ConfigurationStore(Protocol):
    """Synchronous immutable project revision and snapshot persistence."""

    def save_project_revision(
        self, project: ProjectDefinition, expected_previous_revision: int | None
    ) -> SaveResult: ...

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None: ...

    def get_latest_project(self, project_id: str) -> ProjectDefinition | None: ...

    def list_projects(self) -> tuple[ProjectDefinition, ...]: ...

    def save_snapshot(self, snapshot: ConfigurationSnapshot) -> SaveResult: ...

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None: ...


__all__ = [
    "ConfigurationStore",
    "ProjectRevisionConflict",
    "ProjectRevisionMissing",
    "SaveResult",
    "SnapshotConflict",
    "StorageCorruptionError",
    "StorageError",
    "StorageUnavailable",
    "UnsupportedStorageFormat",
]
