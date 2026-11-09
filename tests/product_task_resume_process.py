"""Subprocess helper for Product Task resume transaction-boundary checks."""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path
from typing import Literal

from agent_harness.contracts import ProductTaskResumeRequest, RunScope
from agent_harness.state import (
    ProductTaskResumeAttemptBaseline,
    ProductTaskResumeBaseline,
    ProductTaskResumeClaimEventDraft,
    SQLiteProductTaskResumeStore,
)
from agent_harness.state.invocations import ProviderInvocationKey


def request_json() -> bytes:
    return ProductTaskResumeRequest(
        project_id="project.one", task_id="task.one", client_request_id="request.one"
    ).canonical_request_json.encode("ascii")


def baseline() -> ProductTaskResumeBaseline:
    scope = RunScope(project_id="project.one", task_id="task.one", run_id="run.one")
    attempt_id = "attempt.one"
    return ProductTaskResumeBaseline(
        task_revision=2,
        run_scope=scope,
        run_revision=3,
        attempts=(
            ProductTaskResumeAttemptBaseline(
                attempt_id=attempt_id,
                invocation_key=ProviderInvocationKey(
                    scope=scope,
                    attempt_id=attempt_id,
                    request_id="invocation.one",
                ),
                invocation_observation="ABSENT",
            ),
        ),
    )


def main() -> None:
    path = Path(sys.argv[1])
    phase = sys.argv[2]
    if phase not in {
        "register-before",
        "register-after",
        "admit-before",
        "admit-after",
        "event-before",
        "event-after",
    }:
        raise ValueError("unknown Product Task resume process phase")
    store = SQLiteProductTaskResumeStore(path)
    original_connect = sqlite3.connect
    after_commit = phase.endswith("after")
    operation = phase.split("-", maxsplit=1)[0]
    prior_claim = (
        store.get_claim("project.one", "task.one", "request.one", "claim.one")
        if operation == "event"
        else None
    )

    class ExitOnCommit(sqlite3.Connection):
        def commit(self) -> None:
            if not after_commit:
                os._exit(41 if operation == "register" else 43 if operation == "admit" else 45)
            super().commit()
            os._exit(42 if operation == "register" else 44 if operation == "admit" else 46)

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
    if operation == "register":
        store.register(request_json())
    elif operation == "admit":
        store.admit_claim(
            "project.one",
            "task.one",
            "request.one",
            claim_id="claim.one",
            runtime_id="runtime.one",
            generation=1,
            baseline=baseline(),
        )
    else:
        if prior_claim is None:
            raise ValueError("preexisting claim is missing")
        event = ProductTaskResumeClaimEventDraft(
            event_id="event.crash",
            event_kind="NO_DISPATCH",
            recorded_at=prior_claim.events[0].recorded_at + timedelta(seconds=1),
            outcome="VERIFIED_NOT_STARTED",
            task_revision=4,
            run_scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            run_revision=5,
            evidence_sha256="a" * 64,
        )
        store.record_claim_event("project.one", "task.one", "request.one", "claim.one", event)
    raise AssertionError("commit boundary did not terminate the process")


if __name__ == "__main__":
    main()
