from __future__ import annotations

import asyncio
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
from agent_harness.core import DriverBusyError, OfflineRunDriver
from agent_harness.providers import ActionPolicyDecision, FakeProviderAdapter, ProviderAdapterResult
from agent_harness.state import (
    ProviderInvocationPlan,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
)

_RAW_CONNECT = sqlite3.connect
_TARGET = threading.local()


class MeasuredFake:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.adapter = FakeProviderAdapter(fixture_test_only=True)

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
        _record_call(self.root, None, self.adapter.effect_calls)
        stage = sys.argv[2]
        if stage == "adapter_before":
            os._exit(70)
        if stage == "owner_hold":
            (self.root / "owner-ready").write_text("ready", encoding="ascii")
            deadline = time.monotonic() + 10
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
        _record_call(self.root, response, self.adapter.effect_calls)
        if stage == "adapter_after":
            os._exit(71)
        return response


async def _allow(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="measurement fixture allowed")


def _record_call(root: Path, response: ProviderAdapterResult | None, effects: int) -> None:
    connection = _RAW_CONNECT(root / "measurement.sqlite")
    try:
        if response is None:
            connection.execute("INSERT INTO calls DEFAULT VALUES")
        else:
            connection.execute(
                "INSERT INTO observations(response_json, effect_count) VALUES (?, ?)",
                (response.model_dump_json(), effects),
            )
        connection.commit()
    finally:
        connection.close()


class CrashConnection(sqlite3.Connection):
    def __init__(self, database: Any, *args: Any, **kwargs: Any) -> None:
        self._database_path = str(database)
        super().__init__(database, *args, **kwargs)

    def commit(self) -> None:
        stage = getattr(_TARGET, "stage", None)
        database_name = getattr(_TARGET, "database_name", None)
        if stage is not None and database_name is not None:
            if Path(self._database_path).name == database_name:
                crash_point = f"{stage}_before"
                if sys.argv[2] == crash_point:
                    os._exit(70)
                super().commit()
                if sys.argv[2] == f"{stage}_after":
                    os._exit(71)
                return
        super().commit()


def _install_commit_hooks() -> None:
    from agent_harness.state import sqlite_invocations

    invocation_module = cast(Any, sqlite_invocations)
    original = invocation_module.sqlite3.connect

    def connect(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        kwargs["factory"] = CrashConnection
        return cast(sqlite3.Connection, original(database, *args, **kwargs))

    invocation_module.sqlite3.connect = connect

    def wrap_method(method: Any, stage: str, database_name: str) -> Any:
        def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
            _TARGET.stage = stage
            _TARGET.database_name = database_name
            try:
                return method(self, *args, **kwargs)
            finally:
                _TARGET.stage = None
                _TARGET.database_name = None

        return wrapped

    setattr(
        SQLiteProviderInvocationStore,
        "register_invocation",
        wrap_method(
            SQLiteProviderInvocationStore.register_invocation, "register", "invocations.sqlite"
        ),
    )
    setattr(
        SQLiteProviderInvocationStore,
        "mark_dispatched",
        wrap_method(
            SQLiteProviderInvocationStore.mark_dispatched, "dispatch", "invocations.sqlite"
        ),
    )
    setattr(
        SQLiteProviderInvocationStore,
        "record_response",
        wrap_method(
            SQLiteProviderInvocationStore.record_response, "response", "invocations.sqlite"
        ),
    )
    setattr(
        SQLiteExecutionStore,
        "write_run_bundle",
        wrap_method(SQLiteExecutionStore.write_run_bundle, "projection", "execution.sqlite"),
    )


def _install_graph_hooks() -> None:
    stage = sys.argv[2]
    original_aput = AsyncSqliteSaver.aput
    original_aput_writes = AsyncSqliteSaver.aput_writes

    async def aput(
        self: AsyncSqliteSaver, config: Any, checkpoint: Any, *args: Any, **kwargs: Any
    ) -> Any:
        values = checkpoint.get("channel_values", {})
        is_receipt_checkpoint = values.get("status") == "RECEIVED" and isinstance(
            values.get("receipt_fingerprint"), str
        )
        if stage.startswith("checkpoint_") and is_receipt_checkpoint:
            await self.setup()
            original_commit = self.conn.commit

            async def commit_at_checkpoint_boundary() -> None:
                if stage == "checkpoint_before":
                    os._exit(70)
                await original_commit()
                if stage == "checkpoint_after":
                    os._exit(71)

            setattr(self.conn, "commit", commit_at_checkpoint_boundary)
            try:
                return await original_aput(self, config, checkpoint, *args, **kwargs)
            finally:
                setattr(self.conn, "commit", original_commit)
        return await original_aput(self, config, checkpoint, *args, **kwargs)

    async def aput_writes(
        self: AsyncSqliteSaver,
        config: Any,
        writes: Any,
        task_id: str,
        task_path: str = "",
    ) -> None:
        await original_aput_writes(self, config, writes, task_id, task_path)
        if stage == "pending_write_after" and any(channel == "status" for channel, _ in writes):
            os._exit(72)

    setattr(AsyncSqliteSaver, "aput", aput)
    setattr(AsyncSqliteSaver, "aput_writes", aput_writes)


def main() -> None:
    root = Path(sys.argv[1])
    plan = ProviderInvocationPlan.model_validate_json((root / "fixture-plan.json").read_text())
    stage = sys.argv[2]
    try:
        driver = OfflineRunDriver(root, fixture_test_only=True)
    except DriverBusyError:
        if stage == "lock_probe":
            print("BUSY")
            return
        raise
    connection = _RAW_CONNECT(root / "measurement.sqlite")
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS observations "
            "(id INTEGER PRIMARY KEY, response_json TEXT NOT NULL, effect_count INTEGER NOT NULL)"
        )
        connection.commit()
    finally:
        connection.close()

    _install_commit_hooks()
    _install_graph_hooks()
    adapter = MeasuredFake(root)
    observation = asyncio.run(driver.run(plan, adapter, authorizer=_allow))
    print(observation.status)


if __name__ == "__main__":
    main()
