"""Durable configuration persistence interfaces and implementations."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

_MODULES = {
    "ArtifactHistoryError": "execution",
    "ArtifactContentConflict": "artifacts",
    "ArtifactContentSizeError": "artifacts",
    "ArtifactContentStore": "artifacts",
    "ConfigurationStore": "interfaces",
    "ExecutionHistory": "execution",
    "ExecutionStore": "execution",
    "ExecutionStoreConflict": "execution",
    "ExecutionWriteReceipt": "execution",
    "ExecutionWriteRequest": "execution",
    "InvocationPhase": "invocations",
    "InvocationStoreConflict": "invocations",
    "ProjectRevisionConflict": "interfaces",
    "ProjectRevisionMissing": "interfaces",
    "ProviderInvocationKey": "invocations",
    "ProviderInvocationPlan": "invocations",
    "ProviderInvocationReceipt": "invocations",
    "ProviderInvocationRecord": "invocations",
    "ProviderInvocationStore": "invocations",
    "ResolvedTaskArtifacts": "execution",
    "RuntimeControlCommandCursor": "runtime_control",
    "RuntimeControlCommandPage": "runtime_control",
    "RuntimeControlCommandRevision": "runtime_control",
    "RuntimeControlHead": "runtime_control",
    "RuntimeControlReceipt": "runtime_control",
    "RuntimeControlStore": "runtime_control",
    "RuntimeControlStoreConflict": "runtime_control",
    "RuntimeControlWriteRequest": "runtime_control",
    "RuntimeEntityRevisionRef": "runtime_control",
    "SQLiteArtifactContentStore": "sqlite_artifacts",
    "SQLiteConfigurationStore": "sqlite_configuration",
    "SQLiteExecutionStore": "sqlite_execution",
    "SQLiteProviderInvocationStore": "sqlite_invocations",
    "SQLiteRuntimeControlStore": "sqlite_runtime_control",
    "SQLiteTaskStore": "sqlite_tasks",
    "SaveResult": "interfaces",
    "SnapshotConflict": "interfaces",
    "StorageCorruptionError": "interfaces",
    "StorageError": "interfaces",
    "StorageUnavailable": "interfaces",
    "StoredExecutionBundle": "execution",
    "StoredTaskRecord": "tasks",
    "TaskClosureEvaluation": "tasks",
    "TaskClosureEvidence": "tasks",
    "TaskClosurePortsMissing": "tasks",
    "TaskKey": "tasks",
    "TaskReferenceError": "tasks",
    "TaskStore": "tasks",
    "TaskStoreConflict": "tasks",
    "TaskWriteReceipt": "tasks",
    "TaskWriteRequest": "tasks",
    "UnsupportedStorageFormat": "interfaces",
    "artifact_locator": "artifacts",
    "read_verified_artifact": "artifacts",
    "resolve_task_artifacts": "execution",
    "validate_execution_write_receipt": "execution",
    "validate_task_write_receipt": "tasks",
}

__all__ = [
    "ConfigurationStore",
    "ArtifactHistoryError",
    "ArtifactContentConflict",
    "ArtifactContentSizeError",
    "ArtifactContentStore",
    "ExecutionHistory",
    "ExecutionStore",
    "ExecutionStoreConflict",
    "ExecutionWriteReceipt",
    "ExecutionWriteRequest",
    "InvocationPhase",
    "InvocationStoreConflict",
    "ProjectRevisionConflict",
    "ProjectRevisionMissing",
    "SaveResult",
    "SnapshotConflict",
    "ResolvedTaskArtifacts",
    "StoredExecutionBundle",
    "SQLiteConfigurationStore",
    "SQLiteArtifactContentStore",
    "SQLiteExecutionStore",
    "SQLiteProviderInvocationStore",
    "SQLiteTaskStore",
    "SQLiteRuntimeControlStore",
    "RuntimeControlHead",
    "RuntimeControlCommandPage",
    "RuntimeControlCommandCursor",
    "RuntimeControlCommandRevision",
    "RuntimeControlReceipt",
    "RuntimeControlStore",
    "RuntimeControlStoreConflict",
    "RuntimeControlWriteRequest",
    "RuntimeEntityRevisionRef",
    "StoredTaskRecord",
    "TaskClosureEvaluation",
    "TaskClosureEvidence",
    "TaskClosurePortsMissing",
    "TaskKey",
    "TaskReferenceError",
    "TaskStore",
    "TaskStoreConflict",
    "TaskWriteReceipt",
    "TaskWriteRequest",
    "ProviderInvocationKey",
    "ProviderInvocationPlan",
    "ProviderInvocationReceipt",
    "ProviderInvocationRecord",
    "ProviderInvocationStore",
    "StorageCorruptionError",
    "StorageError",
    "StorageUnavailable",
    "UnsupportedStorageFormat",
    "resolve_task_artifacts",
    "artifact_locator",
    "read_verified_artifact",
    "validate_execution_write_receipt",
    "validate_task_write_receipt",
]


def __getattr__(name: str) -> object:
    module_name = _MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{module_name}"), name)
    globals()[name] = value
    return value


if TYPE_CHECKING:
    from agent_harness.state.artifacts import (  # noqa: F401
        ArtifactContentConflict,
        ArtifactContentSizeError,
        ArtifactContentStore,
        artifact_locator,
        read_verified_artifact,
    )
    from agent_harness.state.execution import (  # noqa: F401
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
    from agent_harness.state.interfaces import (  # noqa: F401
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
    from agent_harness.state.invocations import (  # noqa: F401
        InvocationPhase,
        InvocationStoreConflict,
        ProviderInvocationKey,
        ProviderInvocationPlan,
        ProviderInvocationReceipt,
        ProviderInvocationRecord,
        ProviderInvocationStore,
    )
    from agent_harness.state.runtime_control import (  # noqa: F401
        RuntimeControlCommandCursor,
        RuntimeControlCommandPage,
        RuntimeControlCommandRevision,
        RuntimeControlHead,
        RuntimeControlReceipt,
        RuntimeControlStore,
        RuntimeControlStoreConflict,
        RuntimeControlWriteRequest,
        RuntimeEntityRevisionRef,
    )
    from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore  # noqa: F401
    from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore  # noqa: F401
    from agent_harness.state.sqlite_execution import SQLiteExecutionStore  # noqa: F401
    from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore  # noqa: F401
    from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore  # noqa: F401
    from agent_harness.state.sqlite_tasks import SQLiteTaskStore  # noqa: F401
    from agent_harness.state.tasks import (  # noqa: F401
        StoredTaskRecord,
        TaskClosureEvaluation,
        TaskClosureEvidence,
        TaskClosurePortsMissing,
        TaskKey,
        TaskReferenceError,
        TaskStore,
        TaskStoreConflict,
        TaskWriteReceipt,
        TaskWriteRequest,
        validate_task_write_receipt,
    )
