"""Child-process worker that runs the fixture Task graph and exits hard at a chosen boundary.

Usage: fixture_task_crash_worker.py ROOT MODE [N]

ROOT holds spec.json (a FixtureTaskSpec), scenario.json ({"scenario": ..., "deny": bool}), the
state directory ./state and the test-only adapter call ledger ./ledger.sqlite (measurement only,
never read by the runner).

MODE is one of:
  plain                    run once and print the observation
  count                    run once; print COMMITS n (data-bearing commits) and write
                           ROOT/commits.json with the database name of each, in order
  hold                     run with the adapter held until ROOT/owner-release exists
  crash_before / crash_after
                           exit hard just before or just after the N-th data-bearing commit
                           (counted across every SQLite database of the process, in order)
  adapter_before / adapter_after
                           exit hard right before the adapter call / right after it returned
  dispatch_before / dispatch_after / response_before / response_after
                           exit hard around the invocation journal dispatch or response commit
  projection_before / projection_after
                           exit hard around the bridge checkpoint projection commit
  bridge_pending_write_after
                           exit hard after the bridge saved its pending node output
  bridge_receipt_checkpoint_before / bridge_receipt_checkpoint_after
                           exit hard around the bridge final receipt checkpoint commit

Exit codes: 70 before a commit, 71 after a commit, 72 after the bridge pending write, 5 on error.
Observations print as one JSON line; BUSY is printed as a normal observation.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any, cast

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent_harness.contracts import (
    ActionIntent,
    AttemptRecord,
    ConfigurationSnapshot,
    ProviderExecutionRequest,
)
from agent_harness.core import FixtureTaskSpec, run_fixture_task
from agent_harness.providers import ActionPolicyDecision, FakeProviderAdapter, ProviderAdapterResult
from agent_harness.state import SQLiteExecutionStore, SQLiteProviderInvocationStore

_RAW_CONNECT = sqlite3.connect
_TARGET = threading.local()
_LOCK = threading.Lock()
_COUNT = 0
_LOG: list[str] = []
_MODE = sys.argv[2]
_ARGUMENT = int(sys.argv[3]) if len(sys.argv) > 3 else 0
_NAMED_COMMITS = {
    "dispatch": "invocations.sqlite",
    "response": "invocations.sqlite",
    "projection": "execution.sqlite",
}


class CrashConnection(sqlite3.Connection):
    def __init__(self, database: Any, *args: Any, **kwargs: Any) -> None:
        self._name = Path(str(database)).name
        super().__init__(database, *args, **kwargs)
        self._seen = self.total_changes

    def commit(self) -> None:
        global _COUNT
        writes = self.in_transaction and self.total_changes != self._seen
        index = 0
        if writes:
            with _LOCK:
                _COUNT += 1
                index = _COUNT
                _LOG.append(self._name)
            if _MODE == "crash_before" and index == _ARGUMENT:
                os._exit(70)
        stage = getattr(_TARGET, "stage", None)
        named = stage is not None and _NAMED_COMMITS[stage] == self._name
        if named and _MODE == f"{stage}_before":
            os._exit(70)
        super().commit()
        if writes:
            self._seen = self.total_changes
            if _MODE == "crash_after" and index == _ARGUMENT:
                os._exit(71)
        if named and _MODE == f"{stage}_after":
            os._exit(71)


def _install_commit_hooks() -> None:
    def connect(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        kwargs["factory"] = CrashConnection
        return cast(sqlite3.Connection, _RAW_CONNECT(database, *args, **kwargs))

    sqlite3.connect = connect  # type: ignore[assignment]

    def wrap(cls: Any, method_name: str, stage: str, applies: Any = None) -> None:
        original = getattr(cls, method_name)

        def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
            if applies is None or applies(*args, **kwargs):
                _TARGET.stage = stage
            try:
                return original(self, *args, **kwargs)
            finally:
                _TARGET.stage = None

        setattr(cls, method_name, wrapped)

    wrap(SQLiteProviderInvocationStore, "mark_dispatched", "dispatch")
    wrap(SQLiteProviderInvocationStore, "record_response", "response")

    def is_bridge_projection(request: Any) -> bool:
        run = request.bundle.run
        return run.checkpoint_ref is not None and run.state == "PENDING"

    wrap(SQLiteExecutionStore, "write_run_bundle", "projection", is_bridge_projection)


def _install_graph_hooks() -> None:
    original_aput = AsyncSqliteSaver.aput
    original_aput_writes = AsyncSqliteSaver.aput_writes

    async def aput(
        self: AsyncSqliteSaver, config: Any, checkpoint: Any, *args: Any, **kwargs: Any
    ) -> Any:
        values = checkpoint.get("channel_values", {})
        is_receipt = values.get("status") == "RECEIVED" and isinstance(
            values.get("receipt_fingerprint"), str
        )
        if _MODE.startswith("bridge_receipt_checkpoint_") and is_receipt:
            await self.setup()
            original_commit = self.conn.commit

            async def commit_at_boundary() -> None:
                if _MODE.endswith("_before"):
                    os._exit(70)
                await original_commit()
                os._exit(71)

            setattr(self.conn, "commit", commit_at_boundary)
            try:
                return await original_aput(self, config, checkpoint, *args, **kwargs)
            finally:
                setattr(self.conn, "commit", original_commit)
        return await original_aput(self, config, checkpoint, *args, **kwargs)

    async def aput_writes(
        self: AsyncSqliteSaver, config: Any, writes: Any, task_id: str, task_path: str = ""
    ) -> None:
        await original_aput_writes(self, config, writes, task_id, task_path)
        # Only the bridge graph has a status channel; the outer task graph never writes one.
        if _MODE == "bridge_pending_write_after" and any(
            channel == "status" for channel, _value in writes
        ):
            os._exit(72)

    setattr(AsyncSqliteSaver, "aput", aput)
    setattr(AsyncSqliteSaver, "aput_writes", aput_writes)


class MeasuredFake:
    """Fake adapter with a test-only call ledger and boundary exits."""

    def __init__(self, root: Path, scenario: Any) -> None:
        self.root = root
        self.adapter = FakeProviderAdapter(fixture_test_only=True, scenario=scenario)

    @property
    def capabilities(self) -> Any:
        return self.adapter.capabilities

    async def execute(
        self,
        request: ProviderExecutionRequest,
        snapshot: ConfigurationSnapshot,
        attempt: AttemptRecord,
        *,
        cancellation: asyncio.Event | None = None,
        authorizer: Any = None,
        actions: tuple[ActionIntent, ...] = (),
    ) -> ProviderAdapterResult:
        _record_call(self.root, "start")
        if _MODE == "adapter_before":
            os._exit(70)
        if _MODE == "hold":
            (self.root / "owner-ready").write_text("ready", encoding="ascii")
            deadline = time.monotonic() + 20
            while not (self.root / "owner-release").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("owner fixture was not released")
                await asyncio.sleep(0.01)
        response = await self.adapter.execute(
            request,
            snapshot,
            attempt,
            cancellation=cancellation,
            authorizer=authorizer,
            actions=actions,
        )
        _record_call(self.root, "end")
        if _MODE == "adapter_after":
            os._exit(71)
        return response


def _record_call(root: Path, phase: str) -> None:
    connection = _RAW_CONNECT(root / "ledger.sqlite")
    try:
        connection.execute("INSERT INTO calls(phase) VALUES (?)", (phase,))
        connection.commit()
    finally:
        connection.close()


async def _allow(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="fixture allowed")


async def _deny(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=False, reason="fixture denied")


def main() -> None:
    root = Path(sys.argv[1])
    spec = FixtureTaskSpec.model_validate_json((root / "spec.json").read_text(encoding="ascii"))
    options = json.loads((root / "scenario.json").read_text(encoding="ascii"))
    connection = _RAW_CONNECT(root / "ledger.sqlite")
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY, phase TEXT NOT NULL)"
        )
        connection.commit()
    finally:
        connection.close()

    _install_commit_hooks()
    _install_graph_hooks()
    adapter = MeasuredFake(root, options["scenario"])
    try:
        observation = asyncio.run(
            run_fixture_task(
                spec,
                root / "state",
                adapter,
                authorizer=_deny if options["deny"] else _allow,
                fixture_test_only=True,
            )
        )
    except Exception as error:
        print(f"ERROR {type(error).__name__}: {error}")
        sys.exit(5)
    print(observation.model_dump_json())
    if _MODE == "count":
        (root / "commits.json").write_text(json.dumps(_LOG), encoding="ascii")
        print(f"COMMITS {_COUNT}")


if __name__ == "__main__":
    main()
