from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from agent_harness.contracts.execution import RunScope
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.state.dispatch import DispatchIntentConflict, FixtureDispatchIntent
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.submissions import FixtureSubmissionReceipt


def make_intent(variant: bool = False) -> FixtureDispatchIntent:
    receipt = FixtureSubmissionReceipt(
        runtime_id="runtime.one",
        submission_id="submission.process.two" if variant else "submission.process",
        scope=RunScope(
            project_id="project.process",
            task_id="task.process",
            run_id="run.process.two" if variant else "run.process",
        ),
        sequence=1,
        request_sha256="1" * 64,
        recorded_at=datetime(2026, 10, 25, 7, tzinfo=UTC),
    )
    return FixtureDispatchIntent(
        test_only=True,
        intent_id="intent.process.two" if variant else "intent.process",
        submission_receipt=receipt,
        owner_identity=RuntimeOwnerIdentity(
            runtime_id="runtime.one", generation=1, owner_token="a" * 64
        ),
        control_revision=1,
        start_command_id="command.process",
        requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        spec_sha256="2" * 64,
        history_sha256="3" * 64,
        prepared_project_revision=1,
        snapshot_id="snapshot.process",
        relative_task_root="fixture-tasks-v1/"
        + hashlib.sha256(
            json.dumps(
                {
                    "mapping_version": 1,
                    "runtime_id": "runtime.one",
                    "project_id": "project.process",
                    "task_id": "task.process",
                },
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("ascii")
        ).hexdigest(),
    )


def wait_for_gate(gate: Path, ready: Path) -> None:
    ready.touch()
    deadline = time.monotonic() + 20
    while not gate.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("race gate timed out")
        time.sleep(0.01)


def main() -> None:
    path = Path(sys.argv[1])
    mode = sys.argv[2]
    if mode == "init-before":
        original = sqlite3.connect

        def connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            connection = cast(sqlite3.Connection, original(*args, **kwargs))
            connection.set_trace_callback(
                lambda statement: os._exit(41) if statement.strip().upper() == "COMMIT" else None
            )
            return connection

        sqlite3.connect = connect  # type: ignore[assignment]
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")
    if mode == "init-after":
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")
        os._exit(42)
    if mode in {"register-before", "register-after"}:
        store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
        if mode == "register-before":
            original_transaction = store._transaction
            from collections.abc import Iterator
            from contextlib import contextmanager

            @contextmanager
            def crash_before_commit(*, write: bool = False) -> Iterator[sqlite3.Connection]:
                with original_transaction(write=write) as connection:
                    yield connection
                    os._exit(43)

            store._transaction = crash_before_commit  # type: ignore[method-assign]
        store.register(make_intent())
        os._exit(44)
    if mode == "race-init":
        wait_for_gate(Path(sys.argv[3]), Path(sys.argv[4]))
        SQLiteFixtureDispatchIntentStore(path, "runtime.one")
        print("ok")
        return
    if mode == "race-register":
        store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
        wait_for_gate(Path(sys.argv[3]), Path(sys.argv[4]))
        print(store.register(make_intent()).receipt.sequence)
        return
    if mode == "race-scope":
        store = SQLiteFixtureDispatchIntentStore(path, "runtime.one")
        wait_for_gate(Path(sys.argv[3]), Path(sys.argv[4]))
        try:
            print(store.register(make_intent(sys.argv[5] == "two")).receipt.sequence)
        except DispatchIntentConflict:
            print("conflict")
            raise SystemExit(9)
        return
    raise SystemExit("unknown process mode")


if __name__ == "__main__":
    main()
