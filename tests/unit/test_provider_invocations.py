import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    ActionRecord,
    AgentDefinition,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    ProviderEventBatch,
    ProviderExecutionRequest,
    ProviderExecutionResult,
    ProviderIdentity,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.providers import ProviderAdapterResult
from agent_harness.state import (
    ExecutionWriteRequest,
    InvocationStoreConflict,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

NOW = datetime(2026, 10, 23, 12, tzinfo=UTC)


def setup(
    tmp_path: Path,
    *,
    format_version: int = 1,
) -> tuple[
    ConfigurationSnapshot, ExecutionBundle, ProviderInvocationPlan, SQLiteProviderInvocationStore
]:
    scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.test")
    project = ProjectDefinition(
        project_id=scope.project_id,
        config_revision=1,
        name="Test project",
        workspace_ref="workspace:test",
        project_type="test",
        enabled_role_ids=("role.test",),
        enabled_agent_ids=("agent.test",),
    )
    role = RoleDefinition(role_id="role.test", revision=1, name="Test role")
    profile = AccountProfile(
        profile_id="profile.test", revision=1, name="Test profile", provider_id="provider.test"
    )
    agent = AgentDefinition(
        agent_id="agent.test",
        revision=1,
        name="Test agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=profile.provider_id,
        profile_id=profile.profile_id,
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.test",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Harness-owned fixture instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )
    step = StepRecord(
        step_id="step.test",
        scope=scope,
        description="Test step",
        agent_id=agent.agent_id,
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.test",
        scope=scope,
        step_id=step.step_id,
        agent_id=agent.agent_id,
        provider_id=agent.provider_id,
        profile_id=profile.profile_id,
        attempt_number=1,
        outcome="RUNNING",
        created_at=NOW,
        updated_at=NOW,
        started_at=NOW,
    )
    intent = ActionIntent(
        action_id="action.test",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id=agent.agent_id,
        snapshot_id=snapshot.snapshot_id,
        operation="write",
        target="fixture",
        arguments_json='{"value":1}',
    )
    action = ActionRecord(intent=intent, created_at=NOW, updated_at=NOW)
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id=scope.task_id,
            project_id=scope.project_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Test journal",
            created_at=NOW,
            updated_at=NOW,
        ),
        run=RunRecord(
            scope=scope,
            snapshot_id=snapshot.snapshot_id,
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        ),
        steps=(step,),
        attempts=(attempt,),
        actions=(action,),
    )
    request = ProviderExecutionRequest(
        request_id="request.test",
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id=agent.agent_id,
        profile_id=profile.profile_id,
        provider=ProviderIdentity(
            provider_id=agent.provider_id, adapter_id="adapter.test", adapter_version="1"
        ),
        instructions="Explicit test input",
        workspace_ref=project.workspace_ref,
        timeout_seconds=30,
    )
    plan = ProviderInvocationPlan(request=request, actions=(intent,))
    config = SQLiteConfigurationStore(tmp_path / "config.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    execution = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    execution.write_run_bundle(ExecutionWriteRequest(write_id="write.test", bundle=bundle))
    store = SQLiteProviderInvocationStore(
        tmp_path / "invocations.sqlite", execution, format_version=format_version
    )
    return snapshot, bundle, plan, store


def incomplete_response(plan: ProviderInvocationPlan) -> ProviderAdapterResult:
    return ProviderAdapterResult(exchange=ProviderEventBatch(request=plan.request))


def unknown_response(plan: ProviderInvocationPlan) -> ProviderAdapterResult:
    result = ProviderExecutionResult(
        request_id=plan.request.request_id,
        scope=plan.request.scope,
        attempt_id=plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
    )
    action = ActionRecord(intent=plan.actions[0], created_at=NOW, updated_at=NOW)
    return ProviderAdapterResult(
        exchange=ProviderEventBatch(request=plan.request, result=result),
        actions=(action,),
        policy_denials=("POLICY_DENIED",),
    )


def test_typed_models_are_strict_frozen_and_roundtrippable(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    assert ProviderInvocationPlan.model_validate_json(plan.model_dump_json()) == plan
    with pytest.raises(ValidationError):
        ProviderInvocationPlan.model_validate(plan.model_dump() | {"unexpected": True})
    with pytest.raises(ValidationError):
        ProviderInvocationKey.model_validate(
            {"scope": plan.request.scope, "attempt_id": "attempt.test"}
        )
    with pytest.raises(ValidationError):
        setattr(plan, "actions", ())
    record = store.register_invocation(plan)
    assert type(record).model_validate_json(record.model_dump_json()) == record


def test_register_dispatch_receipt_replay_and_monotonic_state(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    first = store.register_invocation(plan)
    assert first.phase == "PLANNED"
    assert store.register_invocation(plan) == first
    dispatched = store.mark_dispatched(plan.key)
    assert dispatched.phase == "DISPATCHED"
    assert store.mark_dispatched(plan.key) == dispatched
    response = incomplete_response(plan)
    receipt = store.record_response(plan.key, response)
    assert receipt.response == response
    assert receipt.response.exchange.result is None
    assert store.record_response(plan.key, response) == receipt
    received = store.get_invocation(plan.key)
    assert received is not None and received.phase == "RECEIVED"
    assert store.mark_dispatched(plan.key) == received
    assert ProviderInvocationReceipt.model_validate_json(receipt.model_dump_json()) == receipt


def test_product_store_indexes_session_ref_by_exact_attempt_and_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, plan, store = setup(tmp_path, format_version=3)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    result = ProviderExecutionResult(
        request_id=plan.request.request_id,
        scope=plan.request.scope,
        attempt_id=plan.request.attempt_id,
        outcome="FAILED",
        finished_at=NOW,
        observed_at=NOW,
        effects="NONE",
        provider_session_ref="thread.retained",
    )
    response = ProviderAdapterResult(
        exchange=ProviderEventBatch(request=plan.request, result=result)
    )
    store.record_response(plan.key, response)

    assert store.get_provider_session_ref_for_attempt(plan.request.scope, "attempt.test") == (
        "thread.retained",
        "profile.test",
    )
    monkeypatch.setattr(
        store,
        "get_invocation_for_attempt",
        lambda *_args: pytest.fail("session lookup must read receipt and index together"),
    )
    other_scope = plan.request.scope.model_copy(update={"task_id": "task.other"})
    assert store.get_provider_session_ref_for_attempt(other_scope, "attempt.test") is None
    with sqlite3.connect(store._path) as connection:
        assert connection.execute(
            "SELECT provider_session_ref FROM invocations WHERE attempt_id=?",
            ("attempt.test",),
        ).fetchone() == ("thread.retained",)
        connection.execute(
            "UPDATE invocations SET provider_session_ref=? WHERE attempt_id=?",
            ("thread.stale", "attempt.test"),
        )
    with pytest.raises(StorageCorruptionError, match="does not match its receipt"):
        store.get_provider_session_ref_for_attempt(plan.request.scope, "attempt.test")


def test_invocation_store_version_error_lists_supported_versions(tmp_path: Path) -> None:
    _, _, _, store = setup(tmp_path)
    with pytest.raises(ValueError, match="format_version must be 1, 2 or 3"):
        SQLiteProviderInvocationStore(
            tmp_path / "unsupported.sqlite", store._execution_store, format_version=4
        )


def test_backward_clock_fails_closed_without_breaking_response_replay(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    planned = store.register_invocation(plan)
    with patch("agent_harness.state.sqlite_invocations.datetime") as mocked_datetime:
        mocked_datetime.now.return_value = planned.registered_at - timedelta(seconds=1)
        with pytest.raises(StorageUnavailable, match="clock moved backward"):
            store.mark_dispatched(plan.key)
    assert store.get_invocation(plan.key) == planned

    dispatched = store.mark_dispatched(plan.key)
    dispatch_time = dispatched.dispatched_at
    assert dispatch_time is not None
    response = incomplete_response(plan)
    with patch("agent_harness.state.sqlite_invocations.datetime") as mocked_datetime:
        mocked_datetime.now.return_value = dispatch_time - timedelta(seconds=1)
        with pytest.raises(StorageUnavailable, match="clock moved backward"):
            store.record_response(plan.key, response)
    assert store.get_invocation(plan.key) == dispatched

    receipt = store.record_response(plan.key, response)
    with patch("agent_harness.state.sqlite_invocations.datetime") as mocked_datetime:
        mocked_datetime.now.return_value = dispatch_time - timedelta(seconds=1)
        assert store.record_response(plan.key, response) == receipt
    received = store.get_invocation(plan.key)
    assert received is not None and received.receipt == receipt


def test_unknown_outcome_and_policy_denial_facts_are_retained(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    response = unknown_response(plan)
    receipt = store.record_response(plan.key, response)
    assert receipt.response.exchange.result is not None
    assert receipt.response.exchange.result.outcome == "UNKNOWN"
    assert receipt.response.exchange.result.effects == "UNKNOWN"
    assert receipt.response.policy_denials == ("POLICY_DENIED",)


def test_conflicts_cover_attempt_plan_request_identity_and_changed_response(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    other_key = ProviderInvocationKey(
        scope=plan.request.scope,
        attempt_id=plan.request.attempt_id,
        request_id="request.other",
    )
    assert store.get_invocation(other_key) is None
    with pytest.raises(InvocationStoreConflict):
        store.mark_dispatched(other_key)
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(
            plan.model_copy(
                update={
                    "request": plan.request.model_copy(
                        update={"instructions": "Changed native instructions"}
                    )
                }
            )
        )
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(
            plan.model_copy(
                update={"request": plan.request.model_copy(update={"request_id": "request.other"})}
            )
        )
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(
            plan.model_copy(
                update={
                    "request": plan.request.model_copy(
                        update={
                            "provider": plan.request.provider.model_copy(
                                update={"adapter_version": "2"}
                            )
                        }
                    )
                }
            )
        )
    changed_action = plan.actions[0].model_copy(update={"arguments_json": '{"value":2}'})
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(plan.model_copy(update={"actions": (changed_action,)}))
    store.mark_dispatched(plan.key)
    response = incomplete_response(plan)
    store.record_response(plan.key, response)
    action = ActionRecord(intent=plan.actions[0], created_at=NOW, updated_at=NOW)
    changed = ProviderAdapterResult(
        exchange=ProviderEventBatch(request=plan.request),
        actions=(action,),
        policy_denials=("POLICY_DENIED",),
    )
    with pytest.raises(InvocationStoreConflict):
        store.record_response(plan.key, changed)


def test_response_requires_dispatch_and_exact_action_and_request_binding(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    with pytest.raises(InvocationStoreConflict):
        store.record_response(plan.key, incomplete_response(plan))
    store.mark_dispatched(plan.key)
    wrong_request = plan.request.model_copy(update={"instructions": "different"})
    with pytest.raises(InvocationStoreConflict):
        store.record_response(
            plan.key,
            incomplete_response(plan).model_copy(
                update={"exchange": ProviderEventBatch(request=wrong_request)}
            ),
        )
    changed_intent = plan.actions[0].model_copy(update={"arguments_json": '{"value":2}'})
    bad_record = ActionRecord(intent=changed_intent, created_at=NOW, updated_at=NOW)
    with pytest.raises(ValidationError):
        ProviderInvocationReceipt(
            plan=plan,
            response=ProviderAdapterResult(
                exchange=ProviderEventBatch(request=plan.request), actions=(bad_record,)
            ),
            received_at=NOW,
        )


def test_wrong_or_missing_run_attempt_and_action_are_rejected(tmp_path: Path) -> None:
    _, bundle, plan, store = setup(tmp_path)
    no_run = SQLiteProviderInvocationStore(
        tmp_path / "missing.sqlite",
        SQLiteExecutionStore(
            tmp_path / "empty-execution.sqlite",
            SQLiteConfigurationStore(tmp_path / "empty-config.sqlite"),
        ),
    )
    with pytest.raises(InvocationStoreConflict):
        no_run.register_invocation(plan)
    no_attempt_plan = plan.model_copy(
        update={"request": plan.request.model_copy(update={"attempt_id": "attempt.other"})}
    )
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(no_attempt_plan)
    changed_intent = plan.actions[0].model_copy(update={"arguments_json": '{"value":2}'})
    missing_intent_plan = plan.model_copy(update={"actions": (changed_intent,)})
    with pytest.raises(InvocationStoreConflict):
        store.register_invocation(missing_intent_plan)
    assert bundle.actions[0].intent == plan.actions[0]


def test_stored_reference_disappearance_is_corruption(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)

    class MissingRunStore:
        def get_run_bundle(self, scope: RunScope) -> None:
            return None

    setattr(store, "_execution_store", MissingRunStore())
    with pytest.raises(StorageCorruptionError):
        store.get_invocation(plan.key)
    with pytest.raises(StorageCorruptionError):
        store.register_invocation(plan)


def test_stored_request_id_column_corruption_is_rejected(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE invocations SET request_id=?", ("request.other",))
    with pytest.raises(StorageCorruptionError):
        store.get_invocation(plan.key)


@pytest.mark.parametrize("corruption", ["payload", "phase"])
def test_malformed_stored_record_fails_closed(tmp_path: Path, corruption: str) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    with sqlite3.connect(store._path) as connection:
        if corruption == "payload":
            connection.execute("UPDATE invocations SET record_json=?", ("{",))
        else:
            row = connection.execute("SELECT record_json FROM invocations").fetchone()
            connection.execute(
                "UPDATE invocations SET record_json=?",
                (row[0].replace('"phase":"PLANNED"', '"phase":"BROKEN"'),),
            )
    with pytest.raises(StorageCorruptionError):
        store.get_invocation(plan.key)


def test_foreign_and_unknown_sqlite_formats_are_rejected_without_mutation(
    tmp_path: Path,
) -> None:
    _, _, _, store = setup(tmp_path)
    foreign_path = tmp_path / "execution.sqlite"
    unknown_path = tmp_path / "unknown.sqlite"
    with sqlite3.connect(unknown_path) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT)")
        connection.execute("INSERT INTO unrelated VALUES ('preserve')")
    for path in (foreign_path, unknown_path):
        before = path.read_bytes()
        with pytest.raises(UnsupportedStorageFormat):
            SQLiteProviderInvocationStore(path, store._execution_store)
        assert path.read_bytes() == before


def test_sqlite_writer_contention_is_bounded_and_reported(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    contender = SQLiteProviderInvocationStore(store._path, store._execution_store, timeout=0.05)
    blocker = sqlite3.connect(store._path, timeout=0.05, isolation_level=None)
    try:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(StorageUnavailable):
            contender.mark_dispatched(plan.key)
    finally:
        blocker.rollback()
        blocker.close()


def test_sqlite_full_error_is_reported_as_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, plan, store = setup(tmp_path)
    original_connect = sqlite3.connect

    class FullConnection(sqlite3.Connection):
        def __init__(self, database: Any, *args: Any, **kwargs: Any) -> None:
            super().__init__(database, *args, **kwargs)
            self.is_target = str(database) == str(store._path)

        def execute(self, sql: str, parameters: Any = (), /) -> sqlite3.Cursor:
            if self.is_target and sql == "BEGIN IMMEDIATE":
                error = sqlite3.OperationalError("database or disk is full")
                error.sqlite_errorcode = sqlite3.SQLITE_FULL
                error.sqlite_errorname = "SQLITE_FULL"
                raise error
            return super().execute(sql, parameters)

    monkeypatch.setattr(
        sqlite3,
        "connect",
        lambda database, *args, **kwargs: original_connect(
            database, *args, factory=FullConnection, **kwargs
        ),
    )
    with pytest.raises(StorageUnavailable, match="database is full or unavailable"):
        store.register_invocation(plan)


def test_concurrent_exact_registration_has_one_original_record(tmp_path: Path) -> None:
    _, _, plan, existing = setup(tmp_path)
    barrier = Barrier(2)
    invocation_path = tmp_path / "first-open.sqlite"

    def register() -> object:
        contender = SQLiteProviderInvocationStore(invocation_path, existing._execution_store)
        barrier.wait()
        return contender.register_invocation(plan)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(lambda _: register(), range(2))
    assert left == right
    reopened = SQLiteProviderInvocationStore(invocation_path, existing._execution_store)
    assert reopened.get_invocation(plan.key) == left


def test_concurrent_conflicting_first_registrations_have_one_winner(tmp_path: Path) -> None:
    _, _, plan, existing = setup(tmp_path)
    changed = plan.model_copy(
        update={"request": plan.request.model_copy(update={"instructions": "Other plan"})}
    )
    invocation_path = tmp_path / "conflicting-first-open.sqlite"
    barrier = Barrier(2)

    def register(candidate: ProviderInvocationPlan) -> str:
        contender = SQLiteProviderInvocationStore(invocation_path, existing._execution_store)
        barrier.wait()
        try:
            contender.register_invocation(candidate)
        except InvocationStoreConflict:
            return "conflict"
        return "stored"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = tuple(pool.map(register, (plan, changed)))
    assert sorted(outcomes) == ["conflict", "stored"]


def test_concurrent_conflicting_responses_have_one_winner(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    responses = (incomplete_response(plan), unknown_response(plan))
    barrier = Barrier(2)

    def record(response: ProviderAdapterResult) -> str:
        barrier.wait()
        try:
            store.record_response(plan.key, response)
        except InvocationStoreConflict:
            return "conflict"
        return "stored"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = tuple(pool.map(record, responses))
    assert sorted(outcomes) == ["conflict", "stored"]


def test_stored_response_digest_corruption_fails_closed(tmp_path: Path) -> None:
    _, _, plan, store = setup(tmp_path)
    store.register_invocation(plan)
    store.mark_dispatched(plan.key)
    store.record_response(plan.key, incomplete_response(plan))
    with sqlite3.connect(store._path) as connection:
        connection.execute("UPDATE invocations SET receipt_digest=?", ("0" * 64,))
    with pytest.raises(StorageCorruptionError):
        store.get_invocation(plan.key)


@pytest.mark.parametrize(
    ("operation", "crash_before_commit"),
    [
        (operation, before)
        for operation in ("register", "dispatch", "receipt")
        for before in (True, False)
    ],
)
def test_process_exit_before_and_after_actual_commit(
    tmp_path: Path, operation: str, crash_before_commit: bool
) -> None:
    _, _, plan, store = setup(tmp_path)
    if operation != "register":
        store.register_invocation(plan)
    if operation == "receipt":
        store.mark_dispatched(plan.key)
    source = (
        "import os,sqlite3,sys\n"
        "from pathlib import Path\n"
        "from agent_harness.state import (SQLiteConfigurationStore, SQLiteExecutionStore, "
        "SQLiteProviderInvocationStore, ProviderInvocationKey, ProviderInvocationPlan)\n"
        "from agent_harness.providers import ProviderAdapterResult\n"
        "from agent_harness.contracts import ProviderEventBatch\n"
        "path,config_path,execution_path,op,pre=sys.argv[1:]\n"
        "config=SQLiteConfigurationStore(Path(config_path))\n"
        "store=SQLiteProviderInvocationStore(Path(path),SQLiteExecutionStore(Path(execution_path),config))\n"
        "key=ProviderInvocationKey(scope={'project_id':'project.test','task_id':'task.test','run_id':'run.test'},attempt_id='attempt.test',request_id='request.test')\n"
        "candidate=ProviderInvocationPlan.model_validate_json(sys.stdin.read())\n"
        "original_connect=sqlite3.connect\n"
        "class CommitExitConnection(sqlite3.Connection):\n"
        " def __init__(self,database,*args,**kwargs):\n"
        "  super().__init__(database,*args,**kwargs)\n"
        "  self.is_target=str(database)==str(Path(path).resolve())\n"
        " def commit(self):\n"
        "  if self.is_target and pre=='1': os._exit(17)\n"
        "  super().commit()\n"
        "  if self.is_target: os._exit(0)\n"
        "def patched_connect(database,*args,**kwargs):\n"
        " return original_connect(database,*args,factory=CommitExitConnection,**kwargs)\n"
        "sqlite3.connect=patched_connect\n"
        "if op=='register':\n"
        " store.register_invocation(candidate)\n"
        "elif op=='dispatch': store.mark_dispatched(key)\n"
        "else:\n"
        " response=ProviderAdapterResult(exchange=ProviderEventBatch(\n"
        "  request=candidate.request))\n"
        " store.record_response(key,response)\n"
        "os._exit(0)\n"
    )
    config_path = tmp_path / "config.sqlite"
    execution_path = tmp_path / "execution.sqlite"
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            source,
            str(store._path),
            str(config_path),
            str(execution_path),
            operation,
            "1" if crash_before_commit else "0",
        ],
        cwd=Path(__file__).resolve().parents[2],
        check=False,
        env=os.environ.copy(),
        input=plan.model_dump_json().encode(),
        timeout=10,
    )
    assert proc.returncode == (17 if crash_before_commit else 0)
    record = store.get_invocation(plan.key)
    if operation == "register" and crash_before_commit:
        assert record is None
        with sqlite3.connect(store._path) as connection:
            assert connection.execute("SELECT count(*) FROM invocations").fetchone()[0] == 0
        return
    assert record is not None
    expected_phase = {
        "register": "PLANNED",
        "dispatch": "DISPATCHED" if not crash_before_commit else "PLANNED",
        "receipt": "RECEIVED" if not crash_before_commit else "DISPATCHED",
    }[operation]
    assert record.phase == expected_phase
    assert record.plan == plan
    if record.phase == "RECEIVED":
        assert record.receipt is not None
        assert record.receipt.response == incomplete_response(plan)
        with sqlite3.connect(store._path) as connection:
            digest = connection.execute("SELECT receipt_digest FROM invocations").fetchone()[0]
        assert digest == record.receipt.fingerprint
    else:
        assert record.receipt is None
        with sqlite3.connect(store._path) as connection:
            assert (
                connection.execute("SELECT receipt_digest FROM invocations").fetchone()[0] is None
            )
