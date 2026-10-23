import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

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
    ProviderInvocationPlan,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    StorageCorruptionError,
)

NOW = datetime(2026, 10, 23, 12, tzinfo=UTC)


def fixture(
    tmp_path: Path, label: str = "one"
) -> tuple[
    RunScope,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProviderInvocationPlan,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
]:
    scope = RunScope(project_id=f"project.{label}", task_id="task.same", run_id="run.same")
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
        snapshot_id=f"snapshot.{label}",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Test only."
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
        arguments_json="{}",
    )
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id=scope.task_id,
            project_id=scope.project_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Test history lookups",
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
        actions=(ActionRecord(intent=intent, created_at=NOW, updated_at=NOW),),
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
    config = SQLiteConfigurationStore(tmp_path / f"configuration-{label}.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    execution = SQLiteExecutionStore(tmp_path / f"execution-{label}.sqlite", config)
    invocation = SQLiteProviderInvocationStore(tmp_path / f"invocation-{label}.sqlite", execution)
    execution.write_run_bundle(ExecutionWriteRequest(write_id="write.one", bundle=bundle))
    return scope, snapshot, bundle, plan, config, execution, invocation


def test_exact_revision_identity_reopen_and_colliding_scope_labels(tmp_path: Path) -> None:
    scope, _, bundle, _, config, execution, _ = fixture(tmp_path)
    other_scope, _, _, _, _, other_execution, _ = fixture(tmp_path, "two")
    first = execution.write_run_bundle(ExecutionWriteRequest(write_id="write.one", bundle=bundle))
    other = other_execution.get_run_revision(other_scope, 1)
    assert other is not None
    second_bundle = bundle.model_copy(
        update={
            "run": bundle.run.model_copy(
                update={"updated_at": NOW + timedelta(seconds=1), "state": "RUNNING"}
            ),
            "task": bundle.task.model_copy(update={"updated_at": NOW + timedelta(seconds=1)}),
        }
    )
    second = execution.write_run_bundle(
        ExecutionWriteRequest(write_id="write.next", bundle=second_bundle, expected_revision=1)
    )
    reopened = SQLiteExecutionStore(tmp_path / "execution-one.sqlite", config)
    assert reopened.get_run_revision(scope, 1) == first
    assert reopened.get_run_revision(scope, 2) == second
    assert reopened.get_run_revision(scope, 3) is None
    assert other_execution.get_run_revision(other_scope, 1) == other
    assert other_execution.get_run_revision(scope, 1) is None


def test_revision_inputs_are_strict_and_validated_before_db_access(tmp_path: Path) -> None:
    scope, _, _, _, _, execution, _ = fixture(tmp_path)
    with pytest.raises(TypeError):
        execution.get_run_revision(scope, True)
    with pytest.raises(ValueError):
        execution.get_run_revision(scope, 0)
    invalid_scope = scope.model_copy(update={"project_id": "bad id"})
    with pytest.raises(ValueError, match="scope is invalid"):
        execution.get_run_revision(invalid_scope, 1)
    with pytest.raises(TypeError):
        execution.get_run_revision("not a scope", 1)  # type: ignore[arg-type]


def test_revision_lookup_fails_closed_on_chain_corruption(tmp_path: Path) -> None:
    scope, _, bundle, _, _, execution, _ = fixture(tmp_path)
    receipt = execution.write_run_bundle(ExecutionWriteRequest(write_id="write.one", bundle=bundle))
    with sqlite3.connect(tmp_path / "execution-one.sqlite") as connection:
        connection.execute("UPDATE write_receipts SET storage_revision=2 WHERE storage_revision=1")
    with pytest.raises(StorageCorruptionError):
        execution.get_run_revision(scope, 1)
    assert receipt.stored.storage_revision == 1


def test_invocation_lookup_uses_attempt_and_preserves_all_phases(tmp_path: Path) -> None:
    scope, _, _, plan, _, _, invocation = fixture(tmp_path)
    planned = invocation.register_invocation(plan)
    assert invocation.get_invocation_for_attempt(scope, "attempt.test") == planned
    dispatched = invocation.mark_dispatched(plan.key)
    assert invocation.get_invocation_for_attempt(scope, "attempt.test") == dispatched
    response = ProviderAdapterResult(exchange=ProviderEventBatch(request=plan.request))
    received = invocation.record_response(plan.key, response)
    got = invocation.get_invocation_for_attempt(scope, "attempt.test")
    assert got is not None and got.receipt == received
    assert got.phase == "RECEIVED"


def test_unknown_response_and_missing_attempt_do_not_fall_back(tmp_path: Path) -> None:
    scope, _, _, plan, _, _, invocation = fixture(tmp_path)
    invocation.register_invocation(plan)
    invocation.mark_dispatched(plan.key)
    unknown = ProviderExecutionResult(
        request_id=plan.request.request_id,
        scope=scope,
        attempt_id=plan.request.attempt_id,
        outcome="UNKNOWN",
        observed_at=NOW,
        effects="UNKNOWN",
    )
    response = ProviderAdapterResult(
        exchange=ProviderEventBatch(request=plan.request, result=unknown)
    )
    invocation.record_response(plan.key, response)
    record = invocation.get_invocation_for_attempt(scope, "attempt.test")
    assert record is not None and record.receipt is not None
    assert record.receipt.response.exchange.result == unknown
    assert invocation.get_invocation_for_attempt(scope, "attempt.other") is None
    assert (
        invocation.get_invocation_for_attempt(
            RunScope(project_id="project.absent", task_id=scope.task_id, run_id=scope.run_id),
            "attempt.test",
        )
        is None
    )
    with pytest.raises(ValueError):
        invocation.get_invocation_for_attempt(scope, "bad id")
    with pytest.raises(ValueError, match="scope is invalid"):
        invocation.get_invocation_for_attempt(
            scope.model_copy(update={"run_id": "bad id"}), "attempt.test"
        )


def test_lookup_reads_do_not_change_database_bytes_or_row_counts(tmp_path: Path) -> None:
    scope, _, bundle, plan, _, execution, invocation = fixture(tmp_path)
    execution.write_run_bundle(ExecutionWriteRequest(write_id="write.one", bundle=bundle))
    invocation.register_invocation(plan)
    paths = (tmp_path / "execution-one.sqlite", tmp_path / "invocation-one.sqlite")
    before = [path.read_bytes() for path in paths]
    with sqlite3.connect(paths[0]) as connection:
        before_exec_rows = connection.execute("SELECT count(*) FROM write_receipts").fetchone()[0]
    with sqlite3.connect(paths[1]) as connection:
        before_inv_rows = connection.execute("SELECT count(*) FROM invocations").fetchone()[0]
    execution.get_run_revision(scope, 1)
    invocation.get_invocation_for_attempt(scope, "attempt.test")
    assert [path.read_bytes() for path in paths] == before
    with sqlite3.connect(paths[0]) as connection:
        assert (
            connection.execute("SELECT count(*) FROM write_receipts").fetchone()[0]
            == before_exec_rows
        )
    with sqlite3.connect(paths[1]) as connection:
        assert (
            connection.execute("SELECT count(*) FROM invocations").fetchone()[0] == before_inv_rows
        )


def test_invalid_stored_invocation_request_id_is_corruption(tmp_path: Path) -> None:
    scope, _, _, plan, _, _, invocation = fixture(tmp_path)
    invocation.register_invocation(plan)
    with sqlite3.connect(tmp_path / "invocation-one.sqlite") as connection:
        connection.execute("UPDATE invocations SET request_id='bad id'")
    with pytest.raises(StorageCorruptionError, match="request ID is invalid"):
        invocation.get_invocation_for_attempt(scope, "attempt.test")


@pytest.mark.parametrize("column,value", [("record_json", "{}"), ("receipt_digest", "bad")])
def test_invalid_stored_record_or_digest_is_corruption(
    tmp_path: Path, column: str, value: str
) -> None:
    scope, _, _, plan, _, _, invocation = fixture(tmp_path)
    invocation.register_invocation(plan)
    with sqlite3.connect(tmp_path / "invocation-one.sqlite") as connection:
        connection.execute(f"UPDATE invocations SET {column}=?", (value,))
    with pytest.raises(StorageCorruptionError):
        invocation.get_invocation_for_attempt(scope, "attempt.test")


def test_stored_invocation_plan_key_must_match_database_key(tmp_path: Path) -> None:
    scope, _, _, plan, _, _, invocation = fixture(tmp_path)
    invocation.register_invocation(plan)
    modified_plan = plan.model_dump_json().replace("request.test", "request.other")
    with sqlite3.connect(tmp_path / "invocation-one.sqlite") as connection:
        connection.execute("UPDATE invocations SET plan_json=?", (modified_plan,))
    with pytest.raises(StorageCorruptionError, match="key does not match payload"):
        invocation.get_invocation_for_attempt(scope, "attempt.test")
