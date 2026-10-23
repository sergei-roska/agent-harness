"""Child-process worker that publishes one artifact and can exit at a real store commit.

Usage: artifact_publication_crash_worker.py ROOT STAGE KIND NAME

STAGE is plain, sync, recover, or <store>_<before|after> for the content, run and task stores.
KIND is result or report. NAME selects the prepared input files under ROOT/inputs.
All stores live in ROOT under fixed file names prepared by the parent test.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from agent_harness.contracts import ArtifactRecord
from agent_harness.core import (
    ArtifactPublicationConflict,
    TaskEvaluationReport,
    publish_evaluation_report,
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
    "content": ("artifacts.sqlite", SQLiteArtifactContentStore, "save_artifact"),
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


def _install_hooks(root: Path, mode: str) -> None:
    for module in {cls.__module__ for _, cls, _ in _STORES.values()}:
        module_object = cast(Any, sys.modules[module])
        original = _RAW_CONNECT

        def connect(database: Any, *args: Any, _original: Any = original, **kwargs: Any) -> Any:
            kwargs["factory"] = CrashConnection
            return _original(database, *args, **kwargs)

        module_object.sqlite3.connect = connect
    for stage, (database_name, cls, method_name) in _STORES.items():
        before = (
            (lambda: _barrier(root, str(os.getpid())))
            if mode == "sync" and stage == "run"
            else None
        )
        setattr(cls, method_name, _wrap(getattr(cls, method_name), stage, database_name, before))


def main() -> None:
    root = Path(sys.argv[1])
    mode = sys.argv[2]
    kind = sys.argv[3]
    name = sys.argv[4]
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    execution = SQLiteExecutionStore(root / "execution.sqlite", configuration)
    invocations = SQLiteProviderInvocationStore(root / "invocations.sqlite", execution)
    content = SQLiteArtifactContentStore(root / "artifacts.sqlite")
    tasks = SQLiteTaskStore(root / "tasks.sqlite", configuration, execution)
    key = TaskKey.model_validate_json((root / "inputs" / "task-key.json").read_text())
    _install_hooks(root, mode)

    def clock() -> datetime:
        return datetime(2030, 1, 1, tzinfo=UTC)

    try:
        if kind == "result":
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
                clock=clock,
            )
        else:
            report = TaskEvaluationReport.model_validate_json(
                (root / "inputs" / "report.json").read_text()
            )
            arguments = json.loads((root / "inputs" / "report-args.json").read_text())
            publication = publish_evaluation_report(
                report,
                artifact_id=arguments["artifact_id"],
                created_at=datetime.fromisoformat(arguments["created_at"]),
                task_key=key,
                task_store=tasks,
                execution_store=execution,
                content_store=content,
                invocation_history=invocations,
                fixture_test_only=True,
                clock=clock,
            )
    except ArtifactPublicationConflict:
        print("CONFLICT")
        sys.exit(3)
    print(f"OK {publication.run_storage_revision} {publication.task_storage_revision}")


if __name__ == "__main__":
    main()
