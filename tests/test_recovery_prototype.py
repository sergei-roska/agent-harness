from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from agent_harness.contracts.execution import ActionIntent, RunScope

ACTION_ID = "action-1"
THREAD_ID = "thread-1"
RECEIPT_ID = "receipt-1"


class RecoveryState(TypedDict, total=False):
    intent_json: str
    status: str
    result_receipt_id: str
    result_fingerprint: str


class CrashSaver(AsyncSqliteSaver):
    def __init__(self, conn: Any, *, crash: str | None) -> None:
        super().__init__(conn)
        self.crash = crash

    async def aput(
        self, config: RunnableConfig, checkpoint: Any, metadata: Any, new_versions: Any
    ) -> RunnableConfig:
        values = checkpoint.get("channel_values", {})
        if values.get("result_receipt_id"):
            if self.crash == "checkpoint_before":
                os._exit(70)
            result = await super().aput(config, checkpoint, metadata, new_versions)
            if self.crash == "checkpoint_after":
                os._exit(71)
            return result
        return await super().aput(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        await super().aput_writes(config, writes, task_id, task_path)
        if self.crash == "pending_write_after" and any(
            channel == "result_receipt_id" for channel, _ in writes
        ):
            os._exit(72)


def _intent(
    arguments: str = '{"amount":1}', *, attempt_id: str = "attempt-1", scope: RunScope | None = None
) -> ActionIntent:
    return ActionIntent(
        action_id=ACTION_ID,
        scope=scope or RunScope(project_id="project-1", task_id="task-1", run_id="run-1"),
        step_id="step-1",
        attempt_id=attempt_id,
        agent_id="agent-1",
        snapshot_id="snapshot-1",
        operation="fake.increment",
        target="counter",
        arguments_json=arguments,
    )


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def _initialize(root: Path) -> None:
    with _connect(root / "journal.sqlite") as conn:
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS actions ("
            "action_id TEXT PRIMARY KEY, scope_json TEXT NOT NULL, "
            "intent_json TEXT NOT NULL, fingerprint TEXT NOT NULL, "
            "auth_context TEXT NOT NULL, state TEXT NOT NULL, receipt_json TEXT);"
            "CREATE TABLE IF NOT EXISTS projection ("
            "action_id TEXT PRIMARY KEY, state TEXT NOT NULL, checkpoint_ref TEXT);"
        )
    with _connect(root / "effects.sqlite") as conn:
        conn.executescript(
            "CREATE TABLE IF NOT EXISTS invocations ("
            "n INTEGER PRIMARY KEY AUTOINCREMENT, action_id TEXT NOT NULL, "
            "fingerprint TEXT NOT NULL);"
            "CREATE TABLE IF NOT EXISTS effects ("
            "action_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, "
            "receipt_json TEXT NOT NULL);"
        )


def _commit(crash: str | None, boundary: str, conn: sqlite3.Connection) -> None:
    if crash == f"{boundary}_before":
        os._exit(70)
    conn.commit()
    if crash == f"{boundary}_after":
        os._exit(71)


def _journal(root: Path) -> dict[str, Any] | None:
    with _connect(root / "journal.sqlite") as conn:
        row = conn.execute(
            "SELECT action_id, scope_json, intent_json, fingerprint, auth_context, "
            "state, receipt_json FROM actions WHERE action_id=?",
            (ACTION_ID,),
        ).fetchone()
    if row is None:
        return None
    return dict(
        zip(
            (
                "action_id",
                "scope_json",
                "intent_json",
                "fingerprint",
                "auth_context",
                "state",
                "receipt_json",
            ),
            row,
            strict=True,
        )
    )


def _effect(root: Path) -> tuple[int, dict[str, Any] | None]:
    with _connect(root / "effects.sqlite") as conn:
        count = conn.execute("SELECT COUNT(*) FROM invocations").fetchone()[0]
        row = conn.execute(
            "SELECT action_id, fingerprint, receipt_json FROM effects WHERE action_id=?",
            (ACTION_ID,),
        ).fetchone()
    return count, None if row is None else {
        "action_id": row[0],
        "fingerprint": row[1],
        "receipt": json.loads(row[2]),
    }


def _projection(root: Path) -> tuple[str, str | None] | None:
    with _connect(root / "journal.sqlite") as conn:
        row = conn.execute(
            "SELECT state, checkpoint_ref FROM projection WHERE action_id=?", (ACTION_ID,)
        ).fetchone()
    return cast(tuple[str, str | None] | None, row)


async def _checkpoint(root: Path) -> dict[str, Any] | None:
    path = root / "graph.sqlite"
    if not path.exists():
        return None
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        snapshot = await saver.aget_tuple({"configurable": {"thread_id": THREAD_ID}})
        if snapshot is None:
            return None
        values = snapshot.checkpoint.get("channel_values", {})
        state = (
            await _graph(root, None)
            .compile(checkpointer=saver)
            .aget_state({"configurable": {"thread_id": THREAD_ID}})
        )
        return {
            **dict(values),
            "_checkpoint_id": snapshot.config["configurable"]["checkpoint_id"],
            "_pending_writes": bool(snapshot.pending_writes),
            "_pending_values": {
                channel: value for _, channel, value in snapshot.pending_writes or []
            },
            "_has_next": bool(state.next),
        }


def _ensure_intent(root: Path, crash: str | None, requested: ActionIntent) -> dict[str, Any]:
    existing = _journal(root)
    encoded = requested.model_dump_json()
    scope = requested.scope.model_dump_json()
    if existing is not None:
        try:
            persisted = ActionIntent.model_validate_json(existing["intent_json"])
            persisted_scope = RunScope.model_validate_json(existing["scope_json"])
        except ValueError as error:
            raise RuntimeError("intent conflict") from error
        if (
            persisted != requested
            or persisted_scope != requested.scope
            or existing["fingerprint"] != persisted.fingerprint
        ):
            raise RuntimeError("intent conflict")
        return existing
    conn = _connect(root / "journal.sqlite")
    try:
        conn.execute(
            "INSERT INTO actions VALUES (?, ?, ?, ?, ?, 'PLANNED', NULL)",
            (ACTION_ID, scope, encoded, requested.fingerprint, "fake-auth-context-v1"),
        )
        _commit(crash, "intent", conn)
    finally:
        conn.close()
    result = _journal(root)
    assert result is not None
    return result


def _write_receipt(root: Path, crash: str | None, receipt: dict[str, Any]) -> None:
    conn = _connect(root / "journal.sqlite")
    try:
        conn.execute(
            "UPDATE actions SET state='SUCCEEDED', receipt_json=? WHERE action_id=?",
            (json.dumps(receipt, sort_keys=True), ACTION_ID),
        )
        _commit(crash, "receipt", conn)
    finally:
        conn.close()


def _permission() -> bool:
    return os.environ.get("FAKE_PERMISSION", "allow") == "allow"


def _resolve_action(
    root: Path, crash: str | None, requested: ActionIntent
) -> tuple[str, dict[str, Any] | None]:
    action = _ensure_intent(root, crash, requested)
    if action["state"] == "SUCCEEDED":
        try:
            receipt = json.loads(action["receipt_json"])
        except (TypeError, json.JSONDecodeError) as error:
            raise RuntimeError("receipt conflict") from error
        if receipt != {
            "action_id": ACTION_ID,
            "fingerprint": requested.fingerprint,
            "receipt_id": RECEIPT_ID,
        }:
            raise RuntimeError("receipt conflict")
        return "SUCCEEDED", receipt
    if action["state"] == "DISPATCHED":
        _, ledger = _effect(root)
        if ledger is None:
            return "NEEDS_RECONCILIATION", None
        if os.environ.get("FAKE_RECONCILIATION", "supported") != "supported":
            return "NEEDS_RECONCILIATION", None
        receipt = ledger["receipt"]
        if ledger["fingerprint"] != requested.fingerprint or receipt != {
            "action_id": ACTION_ID,
            "fingerprint": requested.fingerprint,
            "receipt_id": RECEIPT_ID,
        }:
            raise RuntimeError("receipt conflict")
        _write_receipt(root, crash, receipt)
        return "SUCCEEDED", receipt
    if action["state"] != "PLANNED":
        raise RuntimeError("intent conflict")
    if not _permission():
        return "DENIED", None
    conn = _connect(root / "journal.sqlite")
    try:
        conn.execute(
            "UPDATE actions SET state='DISPATCHED' WHERE action_id=? AND state='PLANNED'",
            (ACTION_ID,),
        )
        _commit(crash, "dispatch", conn)
    finally:
        conn.close()
    with _connect(root / "effects.sqlite") as conn:
        conn.execute(
            "INSERT INTO invocations(action_id, fingerprint) VALUES (?, ?)",
            (ACTION_ID, requested.fingerprint),
        )
    conn = _connect(root / "effects.sqlite")
    try:
        receipt = {
            "action_id": ACTION_ID,
            "fingerprint": requested.fingerprint,
            "receipt_id": RECEIPT_ID,
        }
        conn.execute(
            "INSERT INTO effects VALUES (?, ?, ?)",
            (ACTION_ID, requested.fingerprint, json.dumps(receipt, sort_keys=True)),
        )
        _commit(crash, "effect", conn)
    finally:
        conn.close()
    _write_receipt(root, crash, receipt)
    return "SUCCEEDED", receipt


def _graph(root: Path, crash: str | None) -> StateGraph[Any, Any, Any, Any]:
    graph = StateGraph(RecoveryState)

    async def perform_action(state: RecoveryState) -> RecoveryState:
        try:
            requested = ActionIntent.model_validate_json(state["intent_json"])
            status, receipt = _resolve_action(root, crash, requested)
        except RuntimeError:
            status, receipt = "INCONSISTENT", None
        if receipt is None:
            return {"status": status}
        return {
            "status": "SUCCEEDED",
            "result_receipt_id": receipt["receipt_id"],
            "result_fingerprint": receipt["fingerprint"],
        }

    graph.add_node("perform_action", perform_action)
    graph.add_edge(START, "perform_action")
    graph.add_edge("perform_action", END)
    return graph


def _expected_receipt(intent: ActionIntent) -> dict[str, str]:
    return {
        "action_id": intent.action_id,
        "fingerprint": intent.fingerprint,
        "receipt_id": RECEIPT_ID,
    }


def _journal_success_matches(root: Path, requested: ActionIntent) -> bool:
    action = _journal(root)
    if action is None or action["state"] != "SUCCEEDED" or not action["receipt_json"]:
        return False
    try:
        stored = ActionIntent.model_validate_json(action["intent_json"])
        stored_scope = RunScope.model_validate_json(action["scope_json"])
        receipt = json.loads(action["receipt_json"])
    except (ValueError, TypeError, json.JSONDecodeError):
        return False
    return (
        stored == requested
        and stored_scope == requested.scope
        and action["fingerprint"] == requested.fingerprint
        and receipt == _expected_receipt(requested)
    )


async def _preflight(root: Path, requested: ActionIntent) -> str | None:
    action = _journal(root)
    checkpoint = await _checkpoint(root)
    if action is not None:
        try:
            stored = ActionIntent.model_validate_json(action["intent_json"])
            stored_scope = RunScope.model_validate_json(action["scope_json"])
        except ValueError:
            return "INCONSISTENT"
        if (
            stored != requested
            or stored_scope != requested.scope
            or action["fingerprint"] != stored.fingerprint
        ):
            return "INCONSISTENT"
    if checkpoint is not None and checkpoint.get("intent_json"):
        try:
            checkpoint_intent = ActionIntent.model_validate_json(checkpoint["intent_json"])
        except ValueError:
            return "INCONSISTENT"
        if checkpoint_intent != requested:
            return "INCONSISTENT"
    if checkpoint is not None:
        pending = checkpoint["_pending_values"]
        pending_claims_success = any(
            key in pending for key in ("status", "result_receipt_id", "result_fingerprint")
        )
        if pending_claims_success and (
            pending.get("status") != "SUCCEEDED"
            or pending.get("result_receipt_id") != RECEIPT_ID
            or pending.get("result_fingerprint") != requested.fingerprint
            or not _journal_success_matches(root, requested)
        ):
            return "INCONSISTENT"
    if checkpoint is not None and checkpoint.get("result_receipt_id"):
        if not _journal_success_matches(root, requested):
            return "INCONSISTENT"
        expected_receipt = _expected_receipt(requested)
        if (
            checkpoint["result_receipt_id"] != expected_receipt["receipt_id"]
            or checkpoint.get("result_fingerprint") != expected_receipt["fingerprint"]
        ):
            return "INCONSISTENT"
    projection = _projection(root)
    if projection is not None:
        if (
            checkpoint is None
            or not checkpoint.get("result_receipt_id")
            or not _journal_success_matches(root, requested)
            or projection != ("SUCCEEDED", checkpoint["_checkpoint_id"])
        ):
            return "INCONSISTENT"
    return None


async def _execute(root: Path, crash: str | None, requested: ActionIntent) -> str:
    _initialize(root)
    preflight = await _preflight(root, requested)
    if preflight:
        return preflight
    config: RunnableConfig = {"configurable": {"thread_id": THREAD_ID}}
    prior_checkpoint = await _checkpoint(root)
    if (
        prior_checkpoint is not None
        and prior_checkpoint.get("result_receipt_id")
        and not prior_checkpoint["_has_next"]
        and not prior_checkpoint["_pending_writes"]
    ):
        result = prior_checkpoint
        checkpoint_id = prior_checkpoint["_checkpoint_id"]
    else:
        async with AsyncSqliteSaver.from_conn_string(str(root / "graph.sqlite")) as saver:
            app = _graph(root, crash).compile(checkpointer=CrashSaver(saver.conn, crash=crash))
            if prior_checkpoint is not None and (
                prior_checkpoint["_has_next"] or prior_checkpoint["_pending_writes"]
            ):
                result = await app.ainvoke(None, config, durability="sync")
            else:
                result = await app.ainvoke(
                    {"intent_json": requested.model_dump_json()}, config, durability="sync"
                )
            if result.get("status") != "SUCCEEDED":
                status = result.get("status")
                return status if isinstance(status, str) else "INCONSISTENT"
    expected_receipt = _expected_receipt(requested)
    if (
        result.get("status") != "SUCCEEDED"
        or result.get("result_receipt_id") != expected_receipt["receipt_id"]
        or result.get("result_fingerprint") != expected_receipt["fingerprint"]
        or not _journal_success_matches(root, requested)
    ):
        return "INCONSISTENT"
    durable_checkpoint = await _checkpoint(root)
    if durable_checkpoint is None:
        return "INCONSISTENT"
    if (
        durable_checkpoint.get("status") != "SUCCEEDED"
        or durable_checkpoint.get("result_receipt_id") != expected_receipt["receipt_id"]
        or durable_checkpoint.get("result_fingerprint") != expected_receipt["fingerprint"]
        or not durable_checkpoint.get("intent_json")
        or not durable_checkpoint.get("_checkpoint_id")
        or durable_checkpoint["_has_next"]
        or durable_checkpoint["_pending_writes"]
        or not _journal_success_matches(root, requested)
    ):
        return "INCONSISTENT"
    try:
        durable_intent = ActionIntent.model_validate_json(durable_checkpoint["intent_json"])
    except ValueError:
        return "INCONSISTENT"
    if durable_intent != requested:
        return "INCONSISTENT"
    checkpoint_id = durable_checkpoint["_checkpoint_id"]
    conn = _connect(root / "journal.sqlite")
    try:
        conn.execute(
            "INSERT INTO projection VALUES (?, 'SUCCEEDED', ?) "
            "ON CONFLICT(action_id) DO UPDATE SET state='SUCCEEDED', "
            "checkpoint_ref=excluded.checkpoint_ref",
            (ACTION_ID, checkpoint_id),
        )
        _commit(crash, "projection", conn)
    finally:
        conn.close()
    return "RECOVERED"


def _worker(root: Path, crash: str | None, intent: ActionIntent | None = None) -> str:
    try:
        return asyncio.run(_execute(root, crash, intent or _intent()))
    except RuntimeError as error:
        if str(error) in {"intent conflict", "receipt conflict"}:
            return "INCONSISTENT"
        raise


def _child(
    root: Path,
    crash: str | None,
    *,
    permission: str = "allow",
    reconciliation: str = "supported",
    intent: ActionIntent | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["FAKE_PERMISSION"] = permission
    env["FAKE_RECONCILIATION"] = reconciliation
    args = [sys.executable, str(Path(__file__).resolve()), "--child", str(root), crash or "none"]
    if intent is not None:
        args.extend(["--intent", intent.model_dump_json()])
    return subprocess.run(args, check=False, capture_output=True, text=True, timeout=15, env=env)


def test_crash_matrix_reopens_each_commit_boundary(tmp_path: Path) -> None:
    expected = {
        "intent_before": (0, 1, True, "RECOVERED"),
        "intent_after": (0, 1, True, "RECOVERED"),
        "dispatch_before": (0, 1, True, "RECOVERED"),
        "dispatch_after": (0, 0, False, "NEEDS_RECONCILIATION"),
        "effect_before": (1, 1, False, "NEEDS_RECONCILIATION"),
        "effect_after": (1, 1, True, "RECOVERED"),
        "receipt_before": (1, 1, True, "RECOVERED"),
        "receipt_after": (1, 1, True, "RECOVERED"),
        "checkpoint_before": (1, 1, True, "RECOVERED"),
        "checkpoint_after": (1, 1, True, "RECOVERED"),
        "projection_before": (1, 1, True, "RECOVERED"),
        "projection_after": (1, 1, True, "RECOVERED"),
    }
    initial_state = {
        "intent_before": (None, False, False),
        "intent_after": ("PLANNED", False, False),
        "dispatch_before": ("PLANNED", False, False),
        "dispatch_after": ("DISPATCHED", False, False),
        "effect_before": ("DISPATCHED", False, False),
        "effect_after": ("DISPATCHED", False, False),
        "receipt_before": ("DISPATCHED", False, False),
        "receipt_after": ("SUCCEEDED", True, False),
        "checkpoint_before": ("SUCCEEDED", True, False),
        "checkpoint_after": ("SUCCEEDED", True, True),
        "projection_before": ("SUCCEEDED", True, True),
        "projection_after": ("SUCCEEDED", True, True),
    }
    for point, (initial_calls, final_calls, final_effect, outcome) in expected.items():
        root = tmp_path / point
        root.mkdir()
        crashed = _child(root, point)
        assert crashed.returncode in {70, 71}, (
            point,
            crashed.returncode,
            crashed.stdout,
            crashed.stderr,
        )
        action = _journal(root)
        calls, effect = _effect(root)
        assert calls == initial_calls, point
        checkpoint = asyncio.run(_checkpoint(root))
        expected_action, has_receipt, has_checkpoint_receipt = initial_state[point]
        assert (None if action is None else action["state"]) == expected_action, point
        assert (action is not None and action["receipt_json"] is not None) is has_receipt, point
        assert (
            checkpoint is not None and checkpoint.get("result_receipt_id") == RECEIPT_ID
        ) is has_checkpoint_receipt, point
        if point == "checkpoint_before":
            assert checkpoint is not None and checkpoint["_has_next"], point
        if point == "checkpoint_after":
            assert (
                checkpoint is not None
                and not checkpoint["_has_next"]
                and not checkpoint["_pending_writes"]
            ), point
        if point == "projection_before":
            assert _projection(root) is None
        recovered = _child(root, None)
        assert recovered.returncode == 0 and recovered.stdout.strip().endswith(outcome), (
            point,
            recovered.stdout,
            recovered.stderr,
        )
        calls, effect = _effect(root)
        assert calls == final_calls, point
        assert (effect is not None) is final_effect, point
        if outcome == "RECOVERED":
            projection = _projection(root)
            checkpoint = asyncio.run(_checkpoint(root))
            assert checkpoint is not None
            assert projection == ("SUCCEEDED", checkpoint["_checkpoint_id"])
            repeated = _child(root, None)
            assert repeated.returncode == 0 and repeated.stdout.strip().endswith("RECOVERED"), point
            assert _effect(root)[0] == final_calls, point
            assert _projection(root) == projection
            repeated_checkpoint = asyncio.run(_checkpoint(root))
            assert repeated_checkpoint is not None
            assert repeated_checkpoint["_checkpoint_id"] == checkpoint["_checkpoint_id"]


def test_unknown_effect_stays_waiting_without_blind_retry(tmp_path: Path) -> None:
    root = tmp_path / "unknown"
    root.mkdir()
    assert _child(root, "effect_before").returncode in {70, 71}
    for _ in range(2):
        result = _child(root, None)
        assert result.returncode == 0 and result.stdout.strip().endswith("NEEDS_RECONCILIATION")
    action = _journal(root)
    assert action is not None and action["state"] == "DISPATCHED"
    assert _effect(root) == (1, None)
    assert _projection(root) is None


def test_cached_success_pending_write_requires_matching_journal_receipt(tmp_path: Path) -> None:
    valid = tmp_path / "valid"
    valid.mkdir()
    crashed = _child(valid, "pending_write_after")
    assert crashed.returncode == 72, (crashed.returncode, crashed.stdout, crashed.stderr)
    raw = asyncio.run(_checkpoint(valid))
    assert raw is not None and raw.get("result_receipt_id") is None
    assert raw["_has_next"] is False and raw["_pending_writes"] is True
    assert raw["_pending_values"] == {
        "status": "SUCCEEDED",
        "result_receipt_id": RECEIPT_ID,
        "result_fingerprint": _intent().fingerprint,
    }
    recovered = _child(valid, None)
    assert recovered.returncode == 0 and recovered.stdout.strip().endswith("RECOVERED")
    assert _effect(valid)[0] == 1
    projection = _projection(valid)
    durable = asyncio.run(_checkpoint(valid))
    assert durable is not None
    assert projection == ("SUCCEEDED", durable["_checkpoint_id"])
    assert durable.get("result_receipt_id") == RECEIPT_ID
    repeated = _child(valid, None)
    assert repeated.returncode == 0 and repeated.stdout.strip().endswith("RECOVERED")
    assert _effect(valid)[0] == 1
    assert _projection(valid) == projection
    repeated_checkpoint = asyncio.run(_checkpoint(valid))
    assert repeated_checkpoint is not None
    assert repeated_checkpoint["_checkpoint_id"] == durable["_checkpoint_id"]

    for case in ("missing", "conflict"):
        root = tmp_path / case
        root.mkdir()
        crashed = _child(root, "pending_write_after")
        assert crashed.returncode == 72
        with _connect(root / "journal.sqlite") as conn:
            if case == "missing":
                conn.execute(
                    "UPDATE actions SET receipt_json=NULL, state='DISPATCHED' WHERE action_id=?",
                    (ACTION_ID,),
                )
            else:
                bad_receipt = {
                    "action_id": "other-action",
                    "fingerprint": _intent().fingerprint,
                    "receipt_id": RECEIPT_ID,
                }
                conn.execute(
                    "UPDATE actions SET receipt_json=? WHERE action_id=?",
                    (json.dumps(bad_receipt), ACTION_ID),
                )
        blocked = _child(root, None)
        assert blocked.returncode == 0 and blocked.stdout.strip().endswith("INCONSISTENT")
        assert _projection(root) is None
        assert _effect(root)[0] == 1


def test_unsupported_reconciliation_of_committed_effect_stays_waiting(tmp_path: Path) -> None:
    root = tmp_path / "unsupported"
    root.mkdir()
    assert _child(root, "receipt_before").returncode in {70, 71}
    for _ in range(2):
        result = _child(root, None, reconciliation="unsupported")
        assert result.returncode == 0 and result.stdout.strip().endswith("NEEDS_RECONCILIATION")
    action = _journal(root)
    assert action is not None and action["state"] == "DISPATCHED"
    assert _effect(root)[0] == 1
    assert _projection(root) is None


def test_revoked_permission_blocks_dispatch_but_not_receipt_replay(tmp_path: Path) -> None:
    planned = tmp_path / "planned"
    planned.mkdir()
    assert _child(planned, "dispatch_before").returncode in {70, 71}
    denied = _child(planned, None, permission="deny")
    assert denied.returncode == 0 and denied.stdout.strip().endswith("DENIED")
    assert _effect(planned) == (0, None)

    receipted = tmp_path / "receipted"
    receipted.mkdir()
    assert _child(receipted, "receipt_after").returncode in {70, 71}
    resumed = _child(receipted, None, permission="deny")
    assert resumed.returncode == 0 and resumed.stdout.strip().endswith("RECOVERED")
    assert _effect(receipted)[0] == 1


def test_changed_intent_scope_arguments_or_attempt_blocks_before_effect(tmp_path: Path) -> None:
    variants = (
        _intent('{"amount":2}'),
        _intent(attempt_id="attempt-2"),
        _intent(scope=RunScope(project_id="project-2", task_id="task-1", run_id="run-1")),
    )
    for index, changed in enumerate(variants):
        root = tmp_path / str(index)
        root.mkdir()
        result = _child(root, None, intent=changed)
        assert result.returncode == 0 and result.stdout.strip().endswith("RECOVERED")
        assert _effect(root)[0] == 1
        wrong = _child(root, None, intent=_intent())
        assert wrong.returncode == 0 and wrong.stdout.strip().endswith("INCONSISTENT")
        assert _effect(root)[0] == 1

    pending = tmp_path / "pinned-pending-intent"
    pending.mkdir()
    assert _child(pending, "intent_before").returncode in {70, 71}
    pending_result = _child(pending, None, intent=_intent('{"amount":2}'))
    assert pending_result.returncode == 0 and pending_result.stdout.strip().endswith("INCONSISTENT")
    assert _effect(pending) == (0, None)


def test_checkpoint_missing_or_conflicting_receipt_blocks_before_dispatch(tmp_path: Path) -> None:
    for case in ("missing", "fingerprint", "action-id", "state"):
        root = tmp_path / case
        root.mkdir()
        assert _child(root, "projection_after").returncode in {70, 71}
        with _connect(root / "journal.sqlite") as conn:
            if case == "missing":
                conn.execute(
                    "UPDATE actions SET receipt_json=NULL, state='DISPATCHED' WHERE action_id=?",
                    (ACTION_ID,),
                )
            elif case == "fingerprint":
                conn.execute(
                    "UPDATE actions SET receipt_json=? WHERE action_id=?",
                    (
                        json.dumps(
                            {"action_id": ACTION_ID, "fingerprint": "bad", "receipt_id": "bad"}
                        ),
                        ACTION_ID,
                    ),
                )
            elif case == "action-id":
                receipt = {
                    "action_id": "other-action",
                    "fingerprint": _intent().fingerprint,
                    "receipt_id": RECEIPT_ID,
                }
                conn.execute(
                    "UPDATE actions SET receipt_json=? WHERE action_id=?",
                    (json.dumps(receipt), ACTION_ID),
                )
            else:
                conn.execute(
                    "UPDATE actions SET state='DISPATCHED' WHERE action_id=?", (ACTION_ID,)
                )
        result = _child(root, None)
        assert result.returncode == 0 and result.stdout.strip().endswith("INCONSISTENT")
        assert _effect(root)[0] == 1


def _main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--child":
        root = Path(sys.argv[2])
        crash = None if sys.argv[3] == "none" else sys.argv[3]
        intent = (
            ActionIntent.model_validate_json(sys.argv[5])
            if len(sys.argv) == 6 and sys.argv[4] == "--intent"
            else None
        )
        print(_worker(root, crash, intent))


if __name__ == "__main__":
    _main()
