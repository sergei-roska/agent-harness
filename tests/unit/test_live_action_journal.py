"""Live action journal: plan field, store format version 2, receipt and Run-bundle rules."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from receipt_digest_fixture import build_pinned_receipt
from test_provider_invocations import NOW, setup
from test_run_terminal_projection import (
    RUN_CREATED,
    T_ACTION_END,
    T_ACTION_START,
    Env,
    StubHistory,
    fingerprint,
    head_bundle,
    make_action,
    make_env,
    make_response,
    make_result,
    project,
    receive_success,
    rewrite_run,
)

from agent_harness.contracts import (
    ActionIntent,
    ActionRecord,
    ProviderEventBatch,
    ProviderExecutionResult,
)
from agent_harness.core import RunProjectionInconsistentEvidence, RunProjectionIneligible
from agent_harness.providers import ProviderAdapterResult
from agent_harness.providers.base import LiveActionDecision
from agent_harness.state import (
    InvocationStoreConflict,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    StorageCorruptionError,
    UnsupportedStorageFormat,
    migrate_provider_invocation_store_v2_to_v3,
)
from agent_harness.state.invocations import (
    InvocationActionJournal,
    LiveActionEntry,
    validate_response_actions,
)

# Produced by develop 3e4b049 (before the live_actions field existed) from build_pinned_receipt().
PINNED_PLAN_JSON = (
    '{"schema_version":1,"request":{"schema_version":1,"request_id":"request.pin",'
    '"snapshot_id":"snapshot.pin","scope":{"schema_version":1,"project_id":"project.pin",'
    '"task_id":"task.pin","run_id":"run.pin"},"step_id":"step.pin","attempt_id":"attempt.pin",'
    '"agent_id":"agent.pin","profile_id":"profile.pin","provider":{"schema_version":1,'
    '"provider_id":"provider.pin","adapter_id":"adapter.pin","adapter_version":"1",'
    '"provider_version":null},"instructions":"pinned instructions",'
    '"workspace_ref":"workspace:pin","model_selection":null,"timeout_seconds":5,'
    '"required_capability_ids":[]},"actions":[]}'
)
PINNED_PLAN_SHA256 = "ff60332f5d185ed8a4bca095a52696dd79910cb8079a78dad6d801e3e7990603"
PINNED_RECEIPT_FINGERPRINT = "0730e219dbfcda19febc8f8f276637af06204a08dd4d77fcdcb523c0be2ddd94"


# ---- helpers -------------------------------------------------------------------------------


def live_setup(
    tmp_path: Path,
) -> tuple[ProviderInvocationPlan, SQLiteProviderInvocationStore, SQLiteProviderInvocationStore]:
    """A live-action plan, a version-2 store for it, and the version-1 store of the same Run."""
    _, _, plan, v1_store = setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    store = SQLiteProviderInvocationStore(tmp_path / "live.sqlite", execution, format_version=2)
    live_plan = ProviderInvocationPlan(
        request=plan.request, actions=plan.actions, live_actions="PROVIDER_REQUESTED"
    )
    return live_plan, store, v1_store


def live_intent(plan: ProviderInvocationPlan, name: str, **changes: Any) -> ActionIntent:
    request = plan.request
    values: dict[str, Any] = {
        "action_id": f"action.{name}",
        "scope": request.scope,
        "step_id": request.step_id,
        "attempt_id": request.attempt_id,
        "agent_id": request.agent_id,
        "snapshot_id": request.snapshot_id,
        "operation": "codex.command_execution.approve",
        "target": "make test",
        "arguments_json": '{"itemId":"cmd-1"}',
    }
    values.update(changes)
    return ActionIntent.model_validate(values)


def allow_decision() -> LiveActionDecision:
    return LiveActionDecision(
        source="AUTHORIZER", allowed=True, reason="ok", answer_json='{"decision":"accept"}'
    )


def decline_decision() -> LiveActionDecision:
    return LiveActionDecision(
        source="ADAPTER_DECLINED",
        allowed=False,
        reason="stop requested",
        answer_json='{"decision":"decline"}',
    )


def response_with(plan: ProviderInvocationPlan, *intents: ActionIntent) -> ProviderAdapterResult:
    return ProviderAdapterResult(
        exchange=ProviderEventBatch(request=plan.request),
        actions=tuple(
            ActionRecord(intent=item, created_at=NOW, updated_at=NOW) for item in intents
        ),
    )


def dispatched(plan: ProviderInvocationPlan, store: SQLiteProviderInvocationStore) -> None:
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)


def raw_rows(path: Path, sql: str) -> list[tuple[Any, ...]]:
    connection = sqlite3.connect(path)
    try:
        return [tuple(row) for row in connection.execute(sql).fetchall()]
    finally:
        connection.close()


# ---- plan field and digest pin -------------------------------------------------------------


def test_none_plan_keeps_pre_change_json_and_receipt_digest() -> None:
    receipt = build_pinned_receipt()
    plan = receipt.plan
    assert plan.live_actions == "NONE"
    assert plan.model_dump_json() == PINNED_PLAN_JSON
    assert hashlib.sha256(plan.model_dump_json().encode()).hexdigest() == PINNED_PLAN_SHA256
    assert "live_actions" not in plan.model_dump(mode="json")
    assert "live_actions" not in plan.model_dump()
    assert receipt.fingerprint == PINNED_RECEIPT_FINGERPRINT
    # Reading back retained plan JSON that never had the field still validates.
    assert ProviderInvocationPlan.model_validate_json(PINNED_PLAN_JSON) == plan


def test_provider_requested_plan_serializes_the_field_and_changes_the_digest() -> None:
    receipt = build_pinned_receipt()
    live = receipt.plan.model_copy(update={"live_actions": "PROVIDER_REQUESTED"})
    assert json.loads(live.model_dump_json())["live_actions"] == "PROVIDER_REQUESTED"
    assert ProviderInvocationPlan.model_validate_json(live.model_dump_json()) == live
    changed = ProviderInvocationReceipt(
        plan=live, response=receipt.response, received_at=receipt.received_at
    )
    assert changed.fingerprint != PINNED_RECEIPT_FINGERPRINT
    with pytest.raises(ValueError):
        ProviderInvocationPlan.model_validate(receipt.plan.model_dump() | {"live_actions": "ALL"})


def test_none_receipt_still_rejects_a_non_planned_action(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    intruder = live_intent(plan, "intruder")
    with pytest.raises(InvocationStoreConflict, match="conflicts with invocation plan"):
        store.record_response(plan.key, response_with(plan, intruder))


# ---- store format versions -----------------------------------------------------------------


def test_v1_and_v2_stores_refuse_each_other_without_migration(tmp_path: Path) -> None:
    live_plan, v2_store, v1_store = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    v1_path, v2_path = tmp_path / "invocations.sqlite", tmp_path / "live.sqlite"
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(v2_path, execution)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(v1_path, execution, format_version=2)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(v2_path, execution, format_version=3)
    # Both still open as their own version and were not modified by the refusals.
    SQLiteProviderInvocationStore(v1_path, execution)
    SQLiteProviderInvocationStore(v2_path, execution, format_version=2)
    assert raw_rows(v1_path, "PRAGMA user_version") == [(1,)]
    assert raw_rows(v2_path, "PRAGMA user_version") == [(2,)]
    assert {row[0] for row in raw_rows(v1_path, "SELECT name FROM sqlite_master")} == {
        "metadata",
        "invocations",
        "sqlite_autoindex_metadata_1",
        "sqlite_autoindex_invocations_1",
    }
    SQLiteProviderInvocationStore(tmp_path / "other.sqlite", execution, format_version=3)
    with pytest.raises(ValueError):
        SQLiteProviderInvocationStore(
            tmp_path / "other-invalid.sqlite", execution, format_version=4
        )
    with pytest.raises(ValueError):
        SQLiteProviderInvocationStore(tmp_path / "other.sqlite", execution, format_version=True)


def test_v2_to_v3_migration_preserves_payloads_and_backfills_session(tmp_path: Path) -> None:
    live_plan, store, _ = live_setup(tmp_path)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    intent = live_intent(live_plan, "migration")
    store.record_live_intent(live_plan.key, intent)
    store.record_live_decision(live_plan.key, intent, allow_decision())
    result = ProviderExecutionResult(
        request_id=live_plan.request.request_id,
        scope=live_plan.request.scope,
        attempt_id=live_plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        provider_session_ref="thread.migrated",
    )
    store.record_response(
        live_plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=live_plan.request, result=result)
        ),
    )
    raw = raw_rows(
        tmp_path / "live.sqlite",
        "SELECT request_id, plan_json, record_json, receipt_digest FROM invocations",
    )
    journal = raw_rows(
        tmp_path / "live.sqlite",
        "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
        "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
        "FROM invocation_live_actions ORDER BY sequence",
    )
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    assert migrate_provider_invocation_store_v2_to_v3(tmp_path / "live.sqlite", execution) == 1
    migrated = SQLiteProviderInvocationStore(tmp_path / "live.sqlite", execution, format_version=3)
    assert (
        migrated.get_provider_session_ref(live_plan.request.scope, live_plan.request.attempt_id)
        == "thread.migrated"
    )
    assert (
        raw_rows(
            tmp_path / "live.sqlite",
            "SELECT request_id, plan_json, record_json, receipt_digest FROM invocations",
        )
        == raw
    )
    assert (
        raw_rows(
            tmp_path / "live.sqlite",
            "SELECT project_id, task_id, run_id, attempt_id, sequence, kind, action_id, "
            "intent_json, decision_source, decision, reason, answer_sent_json, recorded_at "
            "FROM invocation_live_actions ORDER BY sequence",
        )
        == journal
    )


def test_v2_to_v3_migration_rolls_back_on_invalid_receipt(tmp_path: Path) -> None:
    live_plan, store, _ = live_setup(tmp_path)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    result = ProviderExecutionResult(
        request_id=live_plan.request.request_id,
        scope=live_plan.request.scope,
        attempt_id=live_plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        provider_session_ref="thread.invalid",
    )
    store.record_response(
        live_plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=live_plan.request, result=result)
        ),
    )
    path = tmp_path / "live.sqlite"
    before = raw_rows(path, "SELECT record_json, receipt_digest FROM invocations")
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE invocations SET receipt_digest='invalid'")
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    with pytest.raises(StorageCorruptionError):
        migrate_provider_invocation_store_v2_to_v3(path, execution)
    assert raw_rows(path, "PRAGMA user_version") == [(2,)]
    assert "provider_session_ref" not in {
        row[1] for row in raw_rows(path, "PRAGMA table_info(invocations)")
    }
    assert raw_rows(path, "SELECT record_json, receipt_digest FROM invocations") == [
        (before[0][0], "invalid")
    ]


def test_session_binding_scope_conflicts_and_terminal_rules(tmp_path: Path) -> None:
    live_plan, _, _ = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    store = SQLiteProviderInvocationStore(tmp_path / "session.sqlite", execution, format_version=3)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    assert store.bind_provider_session(live_plan.key, "thread.one") == "thread.one"
    assert store.bind_provider_session(live_plan.key, "thread.one") == "thread.one"
    assert (
        store.get_provider_session_ref(live_plan.request.scope, live_plan.request.attempt_id)
        == "thread.one"
    )
    assert (
        store.get_provider_session_ref(
            live_plan.request.scope.model_copy(update={"task_id": "task.other"}),
            live_plan.request.attempt_id,
        )
        is None
    )
    with pytest.raises(InvocationStoreConflict, match="another session"):
        store.bind_provider_session(live_plan.key, "thread.two")
    result = ProviderExecutionResult(
        request_id=live_plan.request.request_id,
        scope=live_plan.request.scope,
        attempt_id=live_plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        provider_session_ref="thread.two",
    )
    with pytest.raises(InvocationStoreConflict, match="differs from binding"):
        store.record_response(
            live_plan.key,
            ProviderAdapterResult(
                exchange=ProviderEventBatch(request=live_plan.request, result=result)
            ),
        )
    result_without_ref = result.model_copy(update={"provider_session_ref": None})
    store.record_response(
        live_plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=live_plan.request, result=result_without_ref)
        ),
    )
    assert (
        store.get_provider_session_ref(live_plan.request.scope, live_plan.request.attempt_id)
        == "thread.one"
    )
    with pytest.raises(InvocationStoreConflict, match="open invocation"):
        store.bind_provider_session(live_plan.key, "thread.one")


def test_v3_reads_reject_session_column_receipt_corruption(tmp_path: Path) -> None:
    live_plan, _, _ = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    path = tmp_path / "session.sqlite"
    store = SQLiteProviderInvocationStore(path, execution, format_version=3)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    store.bind_provider_session(live_plan.key, "thread.bound")
    result = ProviderExecutionResult(
        request_id=live_plan.request.request_id,
        scope=live_plan.request.scope,
        attempt_id=live_plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
        provider_session_ref="thread.bound",
    )
    store.record_response(
        live_plan.key,
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=live_plan.request, result=result)
        ),
    )
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE invocations SET provider_session_ref='thread.corrupt'")
    with pytest.raises(StorageCorruptionError, match="session column"):
        store.get_invocation(live_plan.key)
    with pytest.raises(StorageCorruptionError, match="session column"):
        store.get_invocation_for_attempt(live_plan.request.scope, live_plan.request.attempt_id)
    with pytest.raises(StorageCorruptionError, match="session column"):
        store.get_provider_session_ref(live_plan.request.scope, live_plan.request.attempt_id)


def test_provider_session_query_requires_retained_run_lineage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live_plan, _, _ = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    store = SQLiteProviderInvocationStore(tmp_path / "session.sqlite", execution, format_version=3)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    store.bind_provider_session(live_plan.key, "thread.bound")
    monkeypatch.setattr(execution, "get_run_bundle", lambda scope: None)
    with pytest.raises(StorageCorruptionError, match="Run bundle"):
        store.get_provider_session_ref(live_plan.request.scope, live_plan.request.attempt_id)


def test_provider_session_bind_requires_retained_run_lineage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live_plan, _, _ = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    path = tmp_path / "session.sqlite"
    store = SQLiteProviderInvocationStore(path, execution, format_version=3)
    store.register_invocation(live_plan)
    store.mark_dispatched(live_plan.key)
    monkeypatch.setattr(execution, "get_run_bundle", lambda scope: None)
    with pytest.raises(StorageCorruptionError, match="Run bundle"):
        store.bind_provider_session(live_plan.key, "thread.orphan")
    assert raw_rows(path, "SELECT provider_session_ref FROM invocations") == [(None,)]


def test_invocation_migration_refuses_aliased_ancestor_path(tmp_path: Path) -> None:
    _, _, _ = live_setup(tmp_path)
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="canonical regular"):
        migrate_provider_invocation_store_v2_to_v3(alias / "live.sqlite", execution)
    assert raw_rows(tmp_path / "live.sqlite", "PRAGMA user_version") == [(2,)]


def test_v1_store_refuses_a_live_plan_and_has_no_journal(tmp_path: Path) -> None:
    live_plan, _, v1_store = live_setup(tmp_path)
    with pytest.raises(InvocationStoreConflict, match="cannot journal live actions"):
        v1_store.register_invocation(live_plan)
    plan = plain_plan(live_plan)
    v1_store.register_invocation(plan)
    v1_store.mark_dispatched(plan.key)
    with pytest.raises(InvocationStoreConflict, match="cannot journal live actions"):
        v1_store.record_live_intent(plan.key, live_intent(plan, "one"))
    assert v1_store.get_live_actions(plan.key) == ()


def plain_plan(plan: ProviderInvocationPlan) -> ProviderInvocationPlan:
    return ProviderInvocationPlan(request=plan.request, actions=plan.actions)


def plain_v2_store(tmp_path: Path) -> SQLiteProviderInvocationStore:
    """A second version-2 store over the same Run, for a plan without live actions."""
    execution = SQLiteExecutionStore(
        tmp_path / "execution.sqlite", SQLiteConfigurationStore(tmp_path / "config.sqlite")
    )
    return SQLiteProviderInvocationStore(tmp_path / "plain.sqlite", execution, format_version=2)


# ---- journal writes ------------------------------------------------------------------------


def test_journal_rows_are_committed_before_the_call_returns(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    intent = live_intent(plan, "one")
    entry = store.record_live_intent(plan.key, intent)
    assert (entry.sequence, entry.kind, entry.decision) == (1, "INTENT", None)
    path = tmp_path / "live.sqlite"
    # A second connection sees the row now: it is committed, not pending in a transaction.
    assert raw_rows(path, "SELECT sequence, kind, action_id FROM invocation_live_actions") == [
        (1, "INTENT", "action.one")
    ]
    decision = store.record_live_decision(plan.key, intent, allow_decision())
    assert (decision.sequence, decision.kind) == (2, "DECISION")
    assert raw_rows(
        path,
        "SELECT sequence, kind, decision_source, decision, reason, answer_sent_json "
        "FROM invocation_live_actions ORDER BY sequence",
    ) == [
        (1, "INTENT", None, None, None, None),
        (2, "DECISION", "AUTHORIZER", "ALLOW", "ok", '{"decision":"accept"}'),
    ]
    declined = live_intent(plan, "two")
    store.record_live_intent(plan.key, declined)
    store.record_live_decision(plan.key, declined, decline_decision())
    rows = store.get_live_actions(plan.key)
    assert [(e.sequence, e.kind, e.intent.action_id) for e in rows] == [
        (1, "INTENT", "action.one"),
        (2, "DECISION", "action.one"),
        (3, "INTENT", "action.two"),
        (4, "DECISION", "action.two"),
    ]
    last = rows[-1].decision
    assert last is not None and last.source == "ADAPTER_DECLINED" and not last.allowed
    assert store.get_live_actions_for_attempt(plan.request.scope, plan.request.attempt_id) == rows


def test_journal_hook_adapter_commits_through_a_thread(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    journal = InvocationActionJournal(store, plan.key)
    intent = live_intent(plan, "hooked")

    async def drive() -> None:
        await journal.record_intent(intent)
        await journal.record_decision(intent, allow_decision())

    asyncio.run(drive())
    assert [e.kind for e in store.get_live_actions(plan.key)] == ["INTENT", "DECISION"]


def test_journal_replay_is_idempotent_and_conflicts_are_refused(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    intent = live_intent(plan, "one")
    first = store.record_live_intent(plan.key, intent)
    assert store.record_live_intent(plan.key, intent) == first
    with pytest.raises(InvocationStoreConflict, match="different intent"):
        store.record_live_intent(plan.key, live_intent(plan, "one", target="rm -rf x"))
    with pytest.raises(InvocationStoreConflict, match="conflicts with the journal"):
        store.record_live_intent(plan.key, plan.actions[0])
    with pytest.raises(InvocationStoreConflict, match="conflicts with the journal"):
        store.record_live_decision(plan.key, live_intent(plan, "ghost"), allow_decision())
    decision = store.record_live_decision(plan.key, intent, allow_decision())
    assert store.record_live_decision(plan.key, intent, allow_decision()) == decision
    with pytest.raises(InvocationStoreConflict, match="different decision"):
        store.record_live_decision(plan.key, intent, decline_decision())
    assert len(store.get_live_actions(plan.key)) == 2
    other_scope = intent.model_copy(
        update={"scope": intent.scope.model_copy(update={"run_id": "run.other"})}
    )
    with pytest.raises(InvocationStoreConflict):
        store.record_live_intent(plan.key, other_scope.model_copy(update={"action_id": "action.x"}))


def test_journal_requires_a_live_plan_a_dispatch_marker_and_no_receipt(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    intent = live_intent(plan, "one")
    with pytest.raises(InvocationStoreConflict, match="plan is missing"):
        store.record_live_intent(plan.key, intent)
    store.register_invocation(plan)
    with pytest.raises(InvocationStoreConflict, match="precede the dispatch marker"):
        store.record_live_intent(plan.key, intent)
    store.mark_dispatched(plan.key)
    store.record_live_intent(plan.key, intent)
    store.record_response(plan.key, response_with(plan, intent))
    with pytest.raises(InvocationStoreConflict, match="journal is closed"):
        store.record_live_intent(plan.key, live_intent(plan, "late"))
    # An exact replay of an existing row still answers after the receipt.
    assert store.record_live_intent(plan.key, intent).sequence == 1
    none_plan = plain_plan(plan)
    plain_store = plain_v2_store(tmp_path)
    plain_store.register_invocation(none_plan)  # a plain plan may live in a v2 store
    plain_store.mark_dispatched(none_plan.key)
    with pytest.raises(InvocationStoreConflict, match="does not allow live actions"):
        plain_store.record_live_intent(none_plan.key, live_intent(none_plan, "one"))


def test_journal_is_append_only_and_its_schema_is_validated(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    store.record_live_intent(plan.key, live_intent(plan, "one"))
    path = tmp_path / "live.sqlite"
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            connection.execute("UPDATE invocation_live_actions SET reason='x'")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            connection.execute("DELETE FROM invocation_live_actions")
        connection.execute("DROP TRIGGER invocation_live_actions_no_delete")
        connection.commit()
    finally:
        connection.close()
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    with pytest.raises(UnsupportedStorageFormat):
        SQLiteProviderInvocationStore(path, execution, format_version=2)


# ---- receipts against the journal ----------------------------------------------------------


def test_response_accepts_planned_and_journaled_live_actions_in_sequence_order(
    tmp_path: Path,
) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    one, two = live_intent(plan, "one"), live_intent(plan, "two")
    store.record_live_intent(plan.key, one)
    store.record_live_decision(plan.key, one, allow_decision())
    store.record_live_intent(plan.key, two)  # intent without a decision: still journaled
    response = response_with(plan, plan.actions[0], one, two)
    receipt = store.record_response(plan.key, response)
    assert [a.intent.action_id for a in receipt.response.actions] == [
        "action.test",
        "action.one",
        "action.two",
    ]
    assert store.record_response(plan.key, response) == receipt
    record = store.get_invocation(plan.key)
    assert record is not None and record.receipt == receipt
    assert store.get_invocation_for_attempt(plan.request.scope, plan.request.attempt_id) == record


def test_a_journaled_intent_may_be_absent_from_the_response(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    store.record_live_intent(plan.key, live_intent(plan, "one"))
    store.record_live_intent(plan.key, live_intent(plan, "two"))
    store.record_response(plan.key, response_with(plan, live_intent(plan, "two")))


def test_response_action_not_in_the_journal_is_rejected(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    store.record_live_intent(plan.key, live_intent(plan, "one"))
    with pytest.raises(InvocationStoreConflict, match="conflicts with invocation plan"):
        store.record_response(plan.key, response_with(plan, live_intent(plan, "unknown")))
    record = store.get_invocation(plan.key)
    assert record is not None and record.phase == "DISPATCHED" and record.receipt is None


def test_response_action_with_a_changed_intent_is_rejected(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    store.record_live_intent(plan.key, live_intent(plan, "one"))
    altered = live_intent(plan, "one", arguments_json='{"itemId":"cmd-2"}')
    with pytest.raises(InvocationStoreConflict, match="conflicts with invocation plan"):
        store.record_response(plan.key, response_with(plan, altered))


def test_response_with_reordered_live_actions_is_rejected(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    one, two = live_intent(plan, "one"), live_intent(plan, "two")
    store.record_live_intent(plan.key, one)
    store.record_live_intent(plan.key, two)
    with pytest.raises(InvocationStoreConflict, match="conflicts with invocation plan"):
        store.record_response(plan.key, response_with(plan, two, one))
    store.record_response(plan.key, response_with(plan, one, two))


def test_live_actions_never_authorize_another_invocations_intent(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    foreign = live_intent(plan, "foreign", attempt_id="attempt.other")
    with pytest.raises(InvocationStoreConflict):
        store.record_live_intent(plan.key, foreign)
    with pytest.raises(ValueError):
        ProviderAdapterResult(
            exchange=ProviderEventBatch(request=plan.request),
            actions=(ActionRecord(intent=foreign, created_at=NOW, updated_at=NOW),),
        )


# ---- crash between the journal commit and the answer ---------------------------------------

CRASH_CHILD = """
import os, sys
from pathlib import Path
from agent_harness.contracts import ActionIntent
from agent_harness.providers.base import LiveActionDecision
from agent_harness.state import (
    ProviderInvocationKey, SQLiteConfigurationStore, SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
)
root = Path(sys.argv[1])
key = ProviderInvocationKey.model_validate_json(sys.argv[2])
intent = ActionIntent.model_validate_json(sys.argv[3])
decision = LiveActionDecision.model_validate_json(sys.argv[4])
config = SQLiteConfigurationStore(root / "config.sqlite")
execution = SQLiteExecutionStore(root / "execution.sqlite", config)
store = SQLiteProviderInvocationStore(root / "live.sqlite", execution, format_version=2)
store.record_live_intent(key, intent)
store.record_live_decision(key, intent, decision)
os._exit(9)  # killed after the journal commit, before the answer could be sent
"""


def test_crash_between_journal_commit_and_answer_leaves_rows_and_no_receipt(
    tmp_path: Path,
) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    intent = live_intent(plan, "one")
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            CRASH_CHILD,
            str(tmp_path),
            plan.key.model_dump_json(),
            intent.model_dump_json(),
            allow_decision().model_dump_json(),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 9, completed.stderr
    reopened = SQLiteProviderInvocationStore(
        tmp_path / "live.sqlite",
        SQLiteExecutionStore(
            tmp_path / "execution.sqlite", SQLiteConfigurationStore(tmp_path / "config.sqlite")
        ),
        format_version=2,
    )
    rows = reopened.get_live_actions(plan.key)
    assert [(e.sequence, e.kind) for e in rows] == [(1, "INTENT"), (2, "DECISION")]
    assert rows[1].decision == allow_decision()
    record = reopened.get_invocation(plan.key)
    assert record is not None and record.phase == "DISPATCHED" and record.receipt is None


# ---- stored receipt versus journal ---------------------------------------------------------


def test_tampered_journal_under_a_stored_receipt_is_corruption(tmp_path: Path) -> None:
    plan, store, _ = live_setup(tmp_path)
    dispatched(plan, store)
    intent = live_intent(plan, "one")
    store.record_live_intent(plan.key, intent)
    store.record_response(plan.key, response_with(plan, intent))
    connection = sqlite3.connect(tmp_path / "live.sqlite")
    try:
        connection.execute("DROP TRIGGER invocation_live_actions_no_update")
        connection.execute(
            "UPDATE invocation_live_actions SET intent_json=? ",
            (live_intent(plan, "one", target="other").model_dump_json(),),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(StorageCorruptionError, match="journal contradicts"):
        store.get_invocation(plan.key)
    with pytest.raises(StorageCorruptionError):
        store.get_invocation_for_attempt(plan.request.scope, plan.request.attempt_id)


def test_journal_rows_for_a_plain_plan_are_corruption(tmp_path: Path) -> None:
    live_plan, _, _ = live_setup(tmp_path)
    none_plan = plain_plan(live_plan)
    store = plain_v2_store(tmp_path)
    dispatched(none_plan, store)
    connection = sqlite3.connect(tmp_path / "plain.sqlite")
    try:
        intent = live_intent(none_plan, "one")
        connection.execute(
            "INSERT INTO invocation_live_actions VALUES (?, ?, ?, ?, 1, 'INTENT', ?, ?, "
            "NULL, NULL, NULL, NULL, ?)",
            (
                *none_plan.key.scope.model_dump(exclude={"schema_version"}).values(),
                none_plan.key.attempt_id,
                intent.action_id,
                intent.model_dump_json(),
                NOW.isoformat(),
            ),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(StorageCorruptionError):
        store.get_invocation(none_plan.key)


# ---- the pure validator --------------------------------------------------------------------


def entry(sequence: int, kind: str, intent: ActionIntent) -> LiveActionEntry:
    return LiveActionEntry.model_validate(
        {
            "sequence": sequence,
            "kind": kind,
            "intent": intent,
            "decision": allow_decision() if kind == "DECISION" else None,
            "recorded_at": NOW,
        }
    )


def test_validate_response_actions_is_pure_and_strict() -> None:
    receipt = build_pinned_receipt()
    plan = receipt.plan.model_copy(update={"live_actions": "PROVIDER_REQUESTED"})
    one, two = live_intent(plan, "one"), live_intent(plan, "two")
    rows = (entry(1, "INTENT", one), entry(2, "INTENT", two), entry(3, "DECISION", two))

    def records(*intents: ActionIntent) -> tuple[ActionRecord, ...]:
        return tuple(ActionRecord(intent=i, created_at=NOW, updated_at=NOW) for i in intents)

    validate_response_actions(plan, records(one, two), rows)
    validate_response_actions(plan, records(), rows)
    for bad_actions, bad_rows in (
        (records(two, one), rows),  # reordered
        (records(live_intent(plan, "unknown")), rows),  # not journaled
        (records(live_intent(plan, "one", target="x")), rows),  # not an exact match
        (records(one), ()),  # no journal rows given
        (records(one), (entry(2, "INTENT", one),)),  # sequence gap
        (records(one), (entry(1, "INTENT", one), entry(2, "INTENT", one))),  # duplicate intent
        (records(), (entry(1, "DECISION", one),)),  # decision without an intent
        (
            records(),
            (entry(1, "INTENT", one), entry(2, "DECISION", one), entry(3, "DECISION", one)),
        ),  # two decisions
        (records(), (entry(1, "INTENT", live_intent(plan, "x", agent_id="agent.other")),)),
    ):
        with pytest.raises(ValueError):
            validate_response_actions(plan, bad_actions, bad_rows)
    none_plan = receipt.plan
    with pytest.raises(ValueError, match="without live actions"):
        validate_response_actions(none_plan, (), rows)
    with pytest.raises(ValueError):
        validate_response_actions(none_plan, records(one), ())
    with pytest.raises(ValueError):
        LiveActionEntry.model_validate(
            {
                "sequence": 1,
                "kind": "INTENT",
                "intent": one,
                "decision": allow_decision(),
                "recorded_at": NOW,
            }
        )
    with pytest.raises(ValueError):
        LiveActionDecision(
            source="ADAPTER_DECLINED", allowed=True, reason="x", answer_json='{"a":1}'
        )


# ---- the Run-bundle check ------------------------------------------------------------------


class StubLive:
    def __init__(self, entries: tuple[LiveActionEntry, ...]) -> None:
        self.entries = entries
        self.calls = 0

    def get_live_actions_for_attempt(
        self, scope: Any, attempt_id: str
    ) -> tuple[LiveActionEntry, ...]:
        self.calls += 1
        return self.entries


def live_projection_env(
    tmp_path: Path,
) -> tuple[Env, ProviderInvocationPlan, ActionIntent, ProviderInvocationRecord]:
    """A Run whose bundle holds the planned action and one live action, SUCCEEDED in the receipt."""
    env = make_env(tmp_path)
    plan = ProviderInvocationPlan(
        request=env.plan.request, actions=env.plan.actions, live_actions="PROVIDER_REQUESTED"
    )
    live = live_intent(plan, "one", operation="fake.write")

    def add_live(data: dict[str, Any]) -> None:
        data["actions"] = [
            *data["actions"],
            ActionRecord(intent=live, created_at=RUN_CREATED, updated_at=RUN_CREATED).model_dump(
                mode="python"
            ),
        ]

    rewrite_run(env, add_live)
    live_record = make_action(env).model_copy(update={"intent": live})
    response = make_response(
        env,
        make_result(env, effects="COMPLETE"),
        make_action(env),
        ActionRecord.model_validate(live_record.model_dump(mode="python")),
    )
    record = ProviderInvocationRecord(
        plan=plan,
        registered_at=RUN_CREATED,
        phase="RECEIVED",
        dispatched_at=RUN_CREATED,
        receipt=ProviderInvocationReceipt(
            plan=plan, response=response, received_at=T_ACTION_END + timedelta(seconds=5)
        ),
    )
    return env, plan, live, record


def test_projection_accepts_journaled_live_actions_given_explicitly(tmp_path: Path) -> None:
    env, plan, live, record = live_projection_env(tmp_path)
    rows = (entry(1, "INTENT", live), entry(2, "DECISION", live))
    result = project(env, invocation_history=StubHistory(record), live_actions=StubLive(rows))
    assert result.status == "PROJECTED" and result.run_state == "COMPLETED"
    projected = {item.intent.action_id: item for item in head_bundle(env).bundle.actions}
    assert projected["action.one"].outcome == "SUCCEEDED"
    assert projected["action.publish"].outcome == "SUCCEEDED"


def test_projection_without_the_journal_or_with_a_wrong_one_writes_nothing(
    tmp_path: Path,
) -> None:
    env, plan, live, record = live_projection_env(tmp_path)
    before = fingerprint(env)
    with pytest.raises(RunProjectionIneligible, match="journal is not available"):
        project(env, invocation_history=StubHistory(record))
    other = live_intent(plan, "other")
    for rows in (
        (),  # the journaled row is missing
        (entry(1, "INTENT", other),),  # a different intent is journaled
        (entry(1, "INTENT", live.model_copy(update={"target": "changed"})),),
    ):
        with pytest.raises(RunProjectionInconsistentEvidence, match="neither planned nor"):
            project(env, invocation_history=StubHistory(record), live_actions=StubLive(rows))
    assert fingerprint(env) == before


def test_projection_rejects_live_actions_out_of_journal_order(tmp_path: Path) -> None:
    env, plan, live, record = live_projection_env(tmp_path)
    second = live_intent(plan, "second", operation="fake.write")
    receipt = record.receipt
    assert receipt is not None
    second_record = ActionRecord(
        intent=second,
        outcome="SUCCEEDED",
        created_at=T_ACTION_START,
        updated_at=T_ACTION_END,
        dispatched_at=T_ACTION_START,
        finished_at=T_ACTION_END,
    )
    first_record = next(a for a in receipt.response.actions if a.intent == live)
    response = ProviderAdapterResult(
        exchange=receipt.response.exchange,
        actions=(second_record, first_record),
    )
    reordered = record.model_copy(
        update={
            "receipt": ProviderInvocationReceipt(
                plan=record.plan, response=response, received_at=receipt.received_at
            )
        }
    )
    rows = (entry(1, "INTENT", live), entry(2, "INTENT", second))
    with pytest.raises(RunProjectionInconsistentEvidence):
        project(env, invocation_history=StubHistory(reordered), live_actions=StubLive(rows))


def test_plain_plans_never_read_the_journal(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    receive_success(env)
    live = StubLive(())
    assert project(env, live_actions=live).status == "PROJECTED"
    assert live.calls == 0
