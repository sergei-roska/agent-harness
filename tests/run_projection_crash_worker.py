"""Child-process worker that projects a terminal Run or publishes an artifact at a store commit.

Usage: run_projection_crash_worker.py ROOT STAGE KIND [NAME]

STAGE is plain, sync, sync_first, sync_second, or <store>_<before|after> for the run and task
stores. The sync stages hold the process at a barrier before its Run write until the peer
arrives; sync_second then waits so that its peer commits first.
KIND is project or publish. For publish, NAME selects the prepared record and content under
ROOT/inputs. All stores live in ROOT under fixed file names prepared by the parent test.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_harness.contracts import ArtifactRecord, RunScope
from agent_harness.core import (
    ArtifactPublicationConflict,
    RunProjectionConflict,
    RunProjectionError,
    RunProjectionIneligible,
    project_terminal_run,
    publish_result_artifact,
)
from agent_harness.state import (
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
    TaskKey,
)

_RAW_CONNECT = sqlite3.connect
_TARGET = threading.local()
_STORES = {
    "run": ("execution.sqlite", SQLiteExecutionStore, "write_run_bundle"),
    "task": ("tasks.sqlite", SQLiteTaskStore, "write_task"),
}


class CrashConnection(sqlite3.Connection):
    def __init__(self, database: Any, *args: Any, **kwargs: Any) -> None:
        self._database_path = str(database)
        super().__init__(database, *args, **kwargs)

    def commit(self) -> None:
        stage = getattr(_TARGET, "stage", None)
        database_name = getattr(_TARGET, "database_name", None)
        if stage is not None and Path(self._database_path).name == database_name:
            if sys.argv[2] == f"{stage}_before":
                os._exit(70)
            super().commit()
            if sys.argv[2] == f"{stage}_after":
                os._exit(71)
            return
        super().commit()


def _wrap(method: Any, stage: str, database_name: str, before: Any = None) -> Any:
    def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
        if before is not None:
            before()
        _TARGET.stage = stage
        _TARGET.database_name = database_name
        try:
            return method(self, *args, **kwargs)
        finally:
            _TARGET.stage = None
            _TARGET.database_name = None

    return wrapped


def _barrier(root: Path, name: str) -> None:
    (root / f"ready-{name}").write_text("ready", encoding="ascii")
    deadline = time.monotonic() + 15
    while len(list(root.glob("ready-*"))) < 2:
        if time.monotonic() >= deadline:
            raise TimeoutError("peer worker did not arrive")
        time.sleep(0.005)
    if sys.argv[2] == "sync_second":
        time.sleep(1.0)


def _install_hooks(root: Path, mode: str) -> None:
    for module in {cls.__module__ for _, cls, _ in _STORES.values()}:
        module_object: Any = sys.modules[module]

        def connect(database: Any, *args: Any, **kwargs: Any) -> Any:
            kwargs["factory"] = CrashConnection
            return _RAW_CONNECT(database, *args, **kwargs)

        module_object.sqlite3.connect = connect
    for stage, (database_name, cls, method_name) in _STORES.items():
        before = (
            (lambda: _barrier(root, str(os.getpid())))
            if mode.startswith("sync") and stage == "run"
            else None
        )
        setattr(cls, method_name, _wrap(getattr(cls, method_name), stage, database_name, before))


def main() -> None:
    root = Path(sys.argv[1])
    mode = sys.argv[2]
    kind = sys.argv[3]
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    execution = SQLiteExecutionStore(root / "execution.sqlite", configuration)
    invocations = SQLiteProviderInvocationStore(root / "invocations.sqlite", execution)
    tasks = SQLiteTaskStore(root / "tasks.sqlite", configuration, execution)
    key = TaskKey.model_validate_json((root / "inputs" / "task-key.json").read_text())
    _install_hooks(root, mode)

    try:
        if kind == "project":
            scope = RunScope.model_validate_json((root / "inputs" / "scope.json").read_text())
            projection = project_terminal_run(
                scope,
                execution_store=execution,
                invocation_history=invocations,
                task_store=tasks,
            )
            print(f"OK {projection.status} {projection.run_storage_revision}")
        else:
            name = sys.argv[4]
            content = SQLiteArtifactContentStore(root / "artifacts.sqlite")
            record = ArtifactRecord.model_validate_json(
                (root / "inputs" / f"{name}.record.json").read_text()
            )
            payload = (root / "inputs" / f"{name}.content.bin").read_bytes()
            publication = publish_result_artifact(
                record,
                payload,
                task_key=key,
                task_store=tasks,
                execution_store=execution,
                content_store=content,
                invocation_history=invocations,
                clock=lambda: datetime(2030, 1, 1, tzinfo=UTC),
            )
            print(f"OK {publication.run_storage_revision} {publication.task_storage_revision}")
    except (RunProjectionConflict, ArtifactPublicationConflict):
        print("CONFLICT")
        sys.exit(3)
    except RunProjectionIneligible:
        print("INELIGIBLE")
        sys.exit(4)
    except RunProjectionError as error:
        print(f"ERROR {type(error).__name__}")
        sys.exit(5)


if __name__ == "__main__":
    main()
