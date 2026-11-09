"""Subprocess helper for Product submission transaction-boundary checks."""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Literal

from agent_harness.state import SQLiteProductSubmissionStore


def request_json(
    project_id: str = "project.crash",
    request_id: str = "request.crash",
    goal: str = "Persist this Product submission.",
) -> bytes:
    return (
        '{"project_id":"'
        + project_id
        + '","client_request_id":"'
        + request_id
        + '","expected_project_revision":1,"goal":"'
        + goal
        + '","acceptance_criteria":["Stored request can be recovered."]}'
    ).encode("ascii")


def main() -> None:
    path = Path(sys.argv[1])
    phase = sys.argv[2]
    if phase == "race-register":
        gate = Path(sys.argv[3])
        ready = Path(sys.argv[4])
        ready.write_text("ready", encoding="ascii")
        deadline = time.monotonic() + 20
        while not gate.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("registration race gate was not opened")
            time.sleep(0.01)
        stored = SQLiteProductSubmissionStore(path, timeout=5).register(
            request_json(), "snapshot.initial"
        )
        print(stored.receipt.task_id, flush=True)
        return

    if phase not in {
        "crash-before-commit",
        "crash-after-commit",
        "reconcile-before-commit",
        "reconcile-after-commit",
    }:
        raise ValueError("unknown Product submission process phase")
    store = SQLiteProductSubmissionStore(path)
    original_connect = sqlite3.connect

    class ExitOnCommit(sqlite3.Connection):
        def commit(self) -> None:
            if phase in {"crash-before-commit", "reconcile-before-commit"}:
                os._exit(31 if phase == "crash-before-commit" else 33)
            super().commit()
            os._exit(32 if phase == "crash-after-commit" else 34)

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
    if phase.startswith("reconcile-"):
        store.mark_reconciled(
            sys.argv[3], sys.argv[4], task_revision=3, initial_run_id="run.initial"
        )
    else:
        store.register(request_json(), "snapshot.initial")
    raise AssertionError("commit boundary did not terminate the process")


if __name__ == "__main__":
    main()
