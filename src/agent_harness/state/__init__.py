"""Durable configuration persistence interfaces and implementations."""

from agent_harness.state.interfaces import (
    ConfigurationStore,
    ProjectRevisionConflict,
    ProjectRevisionMissing,
    SaveResult,
    SnapshotConflict,
    StorageCorruptionError,
    StorageError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore

__all__ = [
    "ConfigurationStore",
    "ProjectRevisionConflict",
    "ProjectRevisionMissing",
    "SaveResult",
    "SnapshotConflict",
    "SQLiteConfigurationStore",
    "StorageCorruptionError",
    "StorageError",
    "StorageUnavailable",
    "UnsupportedStorageFormat",
]
