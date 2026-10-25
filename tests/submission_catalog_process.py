"""Benign subprocess helper for catalog transaction-boundary tests."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from agent_harness.contracts import FixtureSubmissionRequest, RunScope
from agent_harness.state import SQLiteFixtureSubmissionStore, SubmissionConflict


def request(
    submission_id: str = "submission.crash",
    project_id: str = "project.crash",
    task_id: str = "task.crash",
    run_id: str = "run.crash",
) -> FixtureSubmissionRequest:
    spec_json = "{}"
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id=submission_id,
        runtime_id="runtime.one",
        actor_ref="actor.one",
        requested_at=datetime(2026, 10, 25, tzinfo=UTC),
        scope=RunScope(project_id=project_id, task_id=task_id, run_id=run_id),
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def main() -> None:
    path = Path(sys.argv[1])
    phase = sys.argv[2]
    if phase.startswith("race-"):
        gate = Path(sys.argv[3])
        ready = Path(sys.argv[4])
        request_args = sys.argv[5:9]
        ready.write_text("ready", encoding="ascii")
        deadline = time.monotonic() + 20
        while not gate.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("race gate was not opened")
            time.sleep(0.01)
        if phase == "race-init":
            SQLiteFixtureSubmissionStore(path, "runtime.one", timeout=5)
            return
        store = SQLiteFixtureSubmissionStore(path, "runtime.one", timeout=5)
        try:
            stored = store.register(request(*request_args))
        except SubmissionConflict as error:
            print("conflict", flush=True)
            raise SystemExit(9) from error
        print(stored.receipt.sequence, flush=True)
        return
    store = SQLiteFixtureSubmissionStore(path, "runtime.one")
    original_connect = sqlite3.connect

    class ExitOnCommit(sqlite3.Connection):
        def commit(self) -> None:
            if phase == "before":
                os._exit(31)
            super().commit()
            os._exit(32)

    def connect(
        database: str | Path,
        timeout: float = 5.0,
        detect_types: int = 0,
        isolation_level: Literal["DEFERRED", "EXCLUSIVE", "IMMEDIATE"] | None = "DEFERRED",
        check_same_thread: bool = True,
        cached_statements: int = 128,
        uri: bool = False,
    ) -> sqlite3.Connection:
        return original_connect(
            database,
            timeout=timeout,
            detect_types=detect_types,
            isolation_level=isolation_level,
            check_same_thread=check_same_thread,
            cached_statements=cached_statements,
            uri=uri,
            factory=ExitOnCommit,
        )

    setattr(sqlite3, "connect", connect)
    store.register(request())
    raise AssertionError("commit hook did not terminate process")


if __name__ == "__main__":
    main()
