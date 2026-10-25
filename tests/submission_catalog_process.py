"""Benign subprocess helper for catalog transaction-boundary tests."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from agent_harness.contracts import FixtureSubmissionRequest, RunScope
from agent_harness.state import SQLiteFixtureSubmissionStore


def request() -> FixtureSubmissionRequest:
    spec_json = "{}"
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id="submission.crash",
        runtime_id="runtime.one",
        actor_ref="actor.one",
        requested_at=datetime(2026, 10, 25, tzinfo=UTC),
        scope=RunScope(project_id="project.crash", task_id="task.crash", run_id="run.crash"),
        spec_json=spec_json,
        spec_sha256=hashlib.sha256(spec_json.encode("ascii")).hexdigest(),
    )


def main() -> None:
    path = Path(sys.argv[1])
    phase = sys.argv[2]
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
