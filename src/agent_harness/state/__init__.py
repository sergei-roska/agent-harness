"""Durable configuration persistence interfaces and implementations."""

from agent_harness.state.execution import (
    ArtifactHistoryError,
    ExecutionHistory,
    ExecutionStore,
    ExecutionStoreConflict,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    ResolvedTaskArtifacts,
    StoredExecutionBundle,
    resolve_task_artifacts,
    validate_execution_write_receipt,
)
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
from agent_harness.state.sqlite_execution import SQLiteExecutionStore

__all__ = [
    "ConfigurationStore",
    "ArtifactHistoryError",
    "ExecutionHistory",
    "ExecutionStore",
    "ExecutionStoreConflict",
    "ExecutionWriteReceipt",
    "ExecutionWriteRequest",
    "ProjectRevisionConflict",
    "ProjectRevisionMissing",
    "SaveResult",
    "SnapshotConflict",
    "ResolvedTaskArtifacts",
    "StoredExecutionBundle",
    "SQLiteConfigurationStore",
    "SQLiteExecutionStore",
    "StorageCorruptionError",
    "StorageError",
    "StorageUnavailable",
    "UnsupportedStorageFormat",
    "resolve_task_artifacts",
    "validate_execution_write_receipt",
]
