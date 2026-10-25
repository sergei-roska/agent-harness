"""Local Runtime ownership primitives and empty-owner control."""

from importlib import import_module
from typing import TYPE_CHECKING

from agent_harness.runtime.local import (
    LocalOwnerError,
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalOwnerPathError,
    LocalOwnerUnavailable,
    LocalProcessObservationError,
    ProcessObservation,
    observe_process,
    read_current_process_identity,
)

__all__ = [
    "LocalOwnerError",
    "LocalOwnerLock",
    "LocalOwnerLockContended",
    "LocalOwnerPathError",
    "LocalOwnerUnavailable",
    "LocalProcessObservationError",
    "ProcessObservation",
    "observe_process",
    "read_current_process_identity",
    "EmptyOwnerCommandResult",
    "EmptyOwnerController",
    "EmptyOwnerError",
    "EmptyOwnerInspection",
    "EmptyOwnerPathError",
    "EmptyOwnerStorageError",
    "EmptyOwnerWaitStatus",
    "EmptyOwnerSpawnError",
    "EmptyOwnerInvalidInput",
]


def __getattr__(name: str) -> object:
    if name not in __all__ or not name.startswith("EmptyOwner"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module("agent_harness.runtime.empty_owner"), name)
    globals()[name] = value
    return value


if TYPE_CHECKING:
    from agent_harness.runtime.empty_owner import (
        EmptyOwnerCommandResult,
        EmptyOwnerController,
        EmptyOwnerError,
        EmptyOwnerInspection,
        EmptyOwnerInvalidInput,
        EmptyOwnerPathError,
        EmptyOwnerSpawnError,
        EmptyOwnerStorageError,
        EmptyOwnerWaitStatus,
    )
