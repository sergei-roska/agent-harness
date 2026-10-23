"""Child-process worker that closes a Task or moves its state at the Task store commit.

Usage: task_closure_crash_worker.py ROOT STAGE KIND

STAGE is plain, sync_first, sync_second, task_before or task_after. The sync stages hold the
process at a barrier right before its Task write until the peer arrives; sync_second then waits
so that its peer commits first. task_before exits just before the Task commit and task_after just
after it.
KIND is close, wait (RUNNING to WAITING_FOR_QUOTA) or resume (WAITING_FOR_QUOTA to RUNNING).
All stores live under ROOT in the layout that the offline driver fixture prepares.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

from agent_harness.contracts import TaskRecord
from agent_harness.core import (
    TaskClosureConflict,
    TaskClosureError,
    TaskClosureIneligible,
    close_task,
)
from agent_harness.state import (
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    TaskKey,
    TaskStoreConflict,
    TaskWriteRequest,
)

_RAW_CONNECT = sqlite3.connect
_TARGET = threading.local()
_DATABASE = "tasks.sqlite"
_STATES = {"wait": "WAITING_FOR_QUOTA", "resume": "RUNNING"}


class CrashConnection(sqlite3.Connection):
    def __init__(self, database: Any, *args: Any, **kwargs: Any) -> None:
        self._database_path = str(database)
        super().__init__(database, *args, **kwargs)

    def commit(self) -> None:
        if getattr(_TARGET, "active", False) and Path(self._database_path).name == _DATABASE:
            if sys.argv[2] == "task_before":
                os._exit(70)
            super().commit()
            if sys.argv[2] == "task_after":
                os._exit(71)
            return
        super().commit()


def _barrier(root: Path) -> None:
    (root / f"ready-{os.getpid()}").write_text("ready", encoding="ascii")
    deadline = time.monotonic() + 15
    while len(list(root.glob("ready-*"))) < 2:
        if time.monotonic() >= deadline:
            raise TimeoutError("peer worker did not arrive")
        time.sleep(0.005)
    if sys.argv[2] == "sync_second":
        time.sleep(1.0)


def _install_hooks(root: Path, mode: str) -> None:
    module: Any = sys.modules[SQLiteTaskStore.__module__]

    def connect(database: Any, *args: Any, **kwargs: Any) -> Any:
        kwargs["factory"] = CrashConnection
        return _RAW_CONNECT(database, *args, **kwargs)

    module.sqlite3.connect = connect
    original = SQLiteTaskStore.write_task

    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        if mode.startswith("sync"):
            _barrier(root)
        _TARGET.active = True
        try:
            return original(self, *args, **kwargs)
        finally:
            _TARGET.active = False

    SQLiteTaskStore.write_task = wrapped  # type: ignore[method-assign]


def main() -> None:
    root = Path(sys.argv[1])
    mode = sys.argv[2]
    kind = sys.argv[3]
    state = root / "state"
    configuration = SQLiteConfigurationStore(state / "configuration.sqlite")
    execution = SQLiteExecutionStore(state / "execution.sqlite", configuration)
    invocations = SQLiteProviderInvocationStore(state / "invocations.sqlite", execution)
    content = SQLiteArtifactContentStore(root / "artifacts.sqlite")
    tasks = SQLiteTaskStore(
        root / _DATABASE,
        configuration,
        execution,
        invocation_history=invocations,
        content_store=content,
    )
    key = TaskKey.model_validate_json((root / "inputs" / "task-key.json").read_text())
    request: TaskWriteRequest | None = None
    if kind != "close":
        head = tasks.get_task(key)
        assert head is not None
        data = head.task.model_dump(mode="python")
        data["state"] = _STATES[kind]
        data["updated_at"] = head.task.updated_at + timedelta(seconds=1)
        request = TaskWriteRequest(
            write_id=f"worker.{kind}.{head.storage_revision + 1}",
            task=TaskRecord.model_validate(data),
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Worker transition.",
            expected_revision=head.storage_revision,
        )
    _install_hooks(root, mode)

    try:
        if request is None:
            closure = close_task(
                key,
                task_store=tasks,
                execution_store=execution,
                invocation_history=invocations,
                content_store=content,
                fixture_test_only=True,
            )
            print(f"OK {closure.status} {closure.task_storage_revision} {closure.task_state}")
        else:
            receipt = tasks.write_task(request)
            print(f"OK TRANSITIONED {receipt.stored.storage_revision}")
    except (TaskClosureConflict, TaskStoreConflict):
        print("CONFLICT")
        sys.exit(3)
    except TaskClosureIneligible:
        print("INELIGIBLE")
        sys.exit(4)
    except TaskClosureError as error:
        print(f"ERROR {type(error).__name__}")
        sys.exit(5)


if __name__ == "__main__":
    main()
