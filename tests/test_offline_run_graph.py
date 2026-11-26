from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any, cast

import httpx
import pytest
import requests
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langsmith.run_helpers import tracing_context
from langsmith.utils import tracing_is_enabled

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    ActionRecord,
    AgentDefinition,
    AttemptRecord,
    CapabilityDeclaration,
    CapabilityEvidence,
    CapabilitySet,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    ProviderEventBatch,
    ProviderExecutionRequest,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.core import (
    AdapterEligibilityError,
    DriverBusyError,
    OfflineRunDriver,
    OfflineRunInconsistent,
    UnsupportedFixtureState,
    decode_checkpoint_ref,
    encode_checkpoint_ref,
)
from agent_harness.providers import (
    ActionPolicyDecision,
    FakeProviderAdapter,
    ProviderAdapterResult,
)
from agent_harness.providers.fake import FakeScenario
from agent_harness.state import (
    ExecutionWriteRequest,
    InvocationStoreConflict,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderInvocationReceipt,
    ProviderInvocationRecord,
    SQLiteProviderInvocationStore,
    UnsupportedStorageFormat,
)

NOW = datetime(2026, 10, 23, 12, tzinfo=UTC)
_RAW_SQLITE_CONNECT = sqlite3.connect


def fixture(
    root: Path,
) -> tuple[OfflineRunDriver, ConfigurationSnapshot, ExecutionBundle, ProviderInvocationPlan]:
    root.mkdir(parents=True, exist_ok=True)
    driver = OfflineRunDriver(root, fixture_test_only=True)
    scope = RunScope(project_id="project.offline", task_id="task.offline", run_id="run.offline")
    identity = FakeProviderAdapter.identity
    project = ProjectDefinition(
        project_id=scope.project_id,
        config_revision=1,
        name="Offline graph fixture",
        workspace_ref="fixture-workspace",
        project_type="test",
        enabled_role_ids=("role.offline",),
        enabled_agent_ids=("agent.offline",),
    )
    role = RoleDefinition(role_id="role.offline", revision=1, name="Fixture role")
    profile = AccountProfile(
        profile_id="profile.offline",
        revision=1,
        name="Fixture profile",
        provider_id=identity.provider_id,
    )
    agent = AgentDefinition(
        agent_id="agent.offline",
        revision=1,
        name="Fixture agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=identity.provider_id,
        profile_id=profile.profile_id,
    )
    snapshot = ConfigurationSnapshot(
        snapshot_id="snapshot.offline",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.offline", revision=1, text="Harness fixture instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )
    step = StepRecord(
        step_id="step.offline",
        scope=scope,
        description="Run the fake adapter",
        agent_id=agent.agent_id,
        state="RUNNING",
        created_at=NOW,
        updated_at=NOW,
    )
    attempt = AttemptRecord(
        attempt_id="attempt.offline",
        scope=scope,
        step_id=step.step_id,
        agent_id=agent.agent_id,
        provider_id=identity.provider_id,
        profile_id=profile.profile_id,
        attempt_number=1,
        outcome="RUNNING",
        created_at=NOW,
        updated_at=NOW,
        started_at=NOW,
    )
    intent = ActionIntent(
        action_id="action.offline",
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id=agent.agent_id,
        snapshot_id=snapshot.snapshot_id,
        operation="fake.write",
        target="fixture-counter",
        arguments_json='{"amount":1}',
    )
    action = ActionRecord(intent=intent, created_at=NOW, updated_at=NOW)
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            task_id=scope.task_id,
            project_id=scope.project_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Exercise the offline graph bridge",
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
        request_id="request.offline",
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        step_id=step.step_id,
        attempt_id=attempt.attempt_id,
        agent_id=agent.agent_id,
        profile_id=profile.profile_id,
        provider=identity,
        instructions="Explicit test-only request",
        workspace_ref=project.workspace_ref,
        timeout_seconds=30,
        required_capability_ids=("execution.fake_fixture",),
    )
    plan = ProviderInvocationPlan(request=request, actions=(intent,))
    driver.configuration_store.save_project_revision(snapshot.project, None)
    driver.configuration_store.save_snapshot(snapshot)
    driver.execution_store.write_run_bundle(
        ExecutionWriteRequest(write_id="write.fixture", bundle=bundle, expected_revision=None)
    )
    return driver, snapshot, bundle, plan


async def allow_action(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="fixture allowed")


async def deny_action(_intent: ActionIntent) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=False, reason="fixture denied")


class IncompleteAdapter:
    def __init__(self, request: ProviderExecutionRequest) -> None:
        self._request = request
        self._fake = FakeProviderAdapter(fixture_test_only=True)
        self.calls = 0

    @property
    def capabilities(self) -> CapabilitySet:
        return self._fake.capabilities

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
        del snapshot, attempt, cancellation, authorizer, actions
        self.calls += 1
        assert request == self._request
        return ProviderAdapterResult(exchange=ProviderEventBatch(request=request))


class IneligibleAdapter:
    def __init__(self, capabilities: CapabilitySet) -> None:
        self._capabilities = capabilities
        self.calls = 0

    @property
    def capabilities(self) -> CapabilitySet:
        return self._capabilities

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
        del request, snapshot, attempt, cancellation, authorizer, actions
        self.calls += 1
        raise AssertionError("ineligible adapter must not be called")


class SignalingFake(FakeProviderAdapter):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(fixture_test_only=True, **kwargs)
        self.started = asyncio.Event()

    async def execute(self, *args: Any, **kwargs: Any) -> ProviderAdapterResult:
        self.started.set()
        return await super().execute(*args, **kwargs)


def test_success_reopen_exact_receipt_and_checkpoint_projection(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, initial_bundle, plan = fixture(tmp_path / "state")
        adapter = FakeProviderAdapter(fixture_test_only=True)
        first = await driver.run(plan, adapter, authorizer=allow_action)

        assert first.status == "RECEIVED"
        assert first.receipt is not None
        assert first.receipt.plan == plan
        assert first.receipt.response.exchange.result is not None
        assert first.receipt.response.exchange.result.outcome == "SUCCEEDED"
        assert first.receipt.response.actions[0].intent == plan.actions[0]
        assert first.graph_checkpoint_id is not None
        assert first.checkpoint_ref == encode_checkpoint_ref(first.graph_checkpoint_id)
        assert decode_checkpoint_ref(first.checkpoint_ref) == first.graph_checkpoint_id
        assert first.storage_revision == 2
        assert first.projection_committed_at is not None
        assert adapter.effect_calls == 1

        saved = driver.execution_store.get_run_bundle(plan.request.scope)
        assert saved is not None
        assert saved.storage_revision == 2
        assert saved.bundle.run.checkpoint_ref == first.checkpoint_ref
        expected = initial_bundle.model_dump(mode="python")
        expected["run"]["checkpoint_ref"] = first.checkpoint_ref
        assert saved.bundle == ExecutionBundle.model_validate(expected)
        assert saved.bundle.task.state == initial_bundle.task.state
        assert saved.bundle.task.updated_at == initial_bundle.task.updated_at
        assert saved.bundle.run.updated_at == initial_bundle.run.updated_at
        assert saved.bundle.attempts == initial_bundle.attempts
        assert saved.bundle.actions == initial_bundle.actions

        raw = await _latest_checkpoint(tmp_path / "state" / "graph.sqlite", plan)
        assert raw is not None
        assert set(raw["channels"]) == {
            "invocation_key",
            "plan_digest",
            "projection_base_revision",
            "status",
            "receipt_fingerprint",
        }
        assert raw["channels"]["status"] == "RECEIVED"
        assert raw["checkpoint_id"] == first.graph_checkpoint_id
        count_before = _checkpoint_count(tmp_path / "state" / "graph.sqlite", plan)

        reopened = OfflineRunDriver(tmp_path / "state", fixture_test_only=True)
        second = await reopened.run(plan, adapter=None)
        final = reopened.execution_store.get_run_bundle(plan.request.scope)
        record = reopened.invocation_store.get_invocation(plan.key)
        assert record is not None and record.phase == "RECEIVED"
        assert second.receipt == first.receipt
        assert second.graph_checkpoint_id == first.graph_checkpoint_id
        assert second.checkpoint_ref == first.checkpoint_ref
        assert second.storage_revision == first.storage_revision
        assert second.projection_committed_at is None
        assert final is not None and final.storage_revision == first.storage_revision
        assert adapter.effect_calls == 1
        assert _checkpoint_count(tmp_path / "state" / "graph.sqlite", plan) == count_before
        assert type(second).model_validate_json(second.model_dump_json()) == second

    asyncio.run(scenario())


def test_checkpoint_reference_encoding_is_lossless_and_rejects_bad_prefixes() -> None:
    saver_id = "1f1cf0fe-23f6-6662-8001-4bb03a9e870f"
    reference = encode_checkpoint_ref(saver_id)
    assert reference == f"checkpoint.{saver_id}"
    assert len(reference) == 47
    assert decode_checkpoint_ref(reference) == saver_id
    with pytest.raises(ValueError, match="unsupported encoding"):
        decode_checkpoint_ref("other." + saver_id)
    with pytest.raises(ValueError, match="invalid encoding"):
        decode_checkpoint_ref("checkpoint.")
    with pytest.raises(ValueError, match="cannot be represented"):
        encode_checkpoint_ref("x" * 60)


@pytest.mark.parametrize(
    "scenario_name", ["AUTHENTICATION", "VERIFIED_QUOTA", "TRANSIENT_FAILURE", "UNKNOWN_OUTCOME"]
)
def test_known_errors_and_unknown_response_remain_receipts(
    tmp_path: Path, scenario_name: FakeScenario
) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / scenario_name.lower())
        adapter = FakeProviderAdapter(fixture_test_only=True, scenario=scenario_name)
        observation = await driver.run(plan, adapter, authorizer=deny_action)
        assert observation.status == "RECEIVED"
        assert observation.receipt is not None
        result = observation.receipt.response.exchange.result
        assert result is not None
        if scenario_name == "UNKNOWN_OUTCOME":
            assert result.outcome == "UNKNOWN"
            assert result.effects == "UNKNOWN"
        else:
            assert result.outcome == "FAILED"
        replay = await driver.run(plan, adapter=None, authorizer=deny_action)
        assert replay.receipt == observation.receipt
        assert adapter.effect_calls == 0

    asyncio.run(scenario())


def test_incomplete_response_is_retained_without_success_inference(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / "incomplete")
        adapter = IncompleteAdapter(plan.request)
        observation = await driver.run(plan, adapter)
        assert observation.status == "RECEIVED"
        assert observation.receipt is not None
        assert observation.receipt.response.exchange.result is None
        replay = await driver.run(plan, adapter=None)
        assert replay.receipt == observation.receipt
        assert adapter.calls == 1

    asyncio.run(scenario())


def test_capability_gate_rejects_non_test_and_missing_evidence(tmp_path: Path) -> None:
    async def scenario() -> None:
        identity = FakeProviderAdapter.identity
        non_test = CapabilitySet(
            provider=identity,
            capabilities=(
                CapabilityDeclaration(
                    capability_id="execution.fake_fixture",
                    status="SUPPORTED",
                    evidence=CapabilityEvidence(
                        source="DOCUMENTATION",
                        reference="not a test",
                        observed_at=NOW,
                        test_only=False,
                    ),
                ),
            ),
        )
        test_driver, _snapshot, _bundle, plan = fixture(tmp_path / "non-test")
        adapter = IneligibleAdapter(non_test)
        with pytest.raises(AdapterEligibilityError, match="test-only evidence"):
            await test_driver.run(plan, adapter)
        record = test_driver.invocation_store.get_invocation(plan.key)
        assert record is not None and record.phase == "PLANNED"
        assert adapter.calls == 0

        no_required = CapabilitySet(
            provider=identity,
            capabilities=(
                CapabilityDeclaration(
                    capability_id="execution.other_fixture",
                    status="SUPPORTED",
                    evidence=CapabilityEvidence(
                        source="TEST",
                        reference="other test",
                        observed_at=NOW,
                        test_only=True,
                    ),
                ),
            ),
        )
        other_driver, _snapshot, _bundle, other_plan = fixture(tmp_path / "missing-required")
        other_adapter = IneligibleAdapter(no_required)
        with pytest.raises(AdapterEligibilityError, match="required adapter capability"):
            await other_driver.run(other_plan, other_adapter)
        assert other_adapter.calls == 0

    asyncio.run(scenario())


def test_receipt_replay_ignores_changed_adapter_and_current_authorizer(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / "receipt-replay")
        adapter = FakeProviderAdapter(fixture_test_only=True)
        first = await driver.run(plan, adapter, authorizer=allow_action)
        denied = await driver.run(plan, adapter=None, authorizer=deny_action)
        assert denied.receipt == first.receipt
        assert denied.storage_revision == first.storage_revision
        assert adapter.effect_calls == 1

        changed = plan.model_copy(
            update={
                "request": plan.request.model_copy(
                    update={"instructions": "different native invocation input"}
                )
            }
        )
        with pytest.raises(InvocationStoreConflict):
            await driver.run(changed, FakeProviderAdapter(fixture_test_only=True))
        assert adapter.effect_calls == 1

        changed_key = ProviderInvocationPlan.model_validate(
            {
                **plan.model_dump(mode="python"),
                "request": plan.request.model_dump(mode="python")
                | {"request_id": "request.offline.changed"},
            }
        )
        with pytest.raises(OfflineRunInconsistent, match="missing graph checkpoint"):
            await driver.run(changed_key, FakeProviderAdapter(fixture_test_only=True))
        assert adapter.effect_calls == 1

    asyncio.run(scenario())


def test_set_cancellation_blocks_dispatch_then_allows_later_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / "event-cancel")
        adapter = FakeProviderAdapter(fixture_test_only=True)
        cancellation = asyncio.Event()
        cancellation.set()
        cancelled = await driver.run(plan, adapter, cancellation=cancellation)
        assert cancelled.status == "CANCELLED_BEFORE_DISPATCH"
        assert cancelled.receipt is None
        record = driver.invocation_store.get_invocation(plan.key)
        assert record is not None and record.phase == "PLANNED"
        assert adapter.effect_calls == 0
        completed = await driver.run(plan, adapter, authorizer=allow_action)
        assert completed.status == "RECEIVED"
        assert adapter.effect_calls == 1

    asyncio.run(scenario())


def test_permission_denial_is_retained_and_does_not_mutate_action_state(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, bundle, plan = fixture(tmp_path / "permission")
        adapter = FakeProviderAdapter(fixture_test_only=True)
        observation = await driver.run(plan, adapter)
        assert observation.receipt is not None
        assert observation.receipt.response.policy_denials == ("POLICY_ABSENT",)
        assert observation.receipt.response.actions[0].outcome == "FAILED"
        assert adapter.effect_calls == 0
        stored = driver.execution_store.get_run_bundle(plan.request.scope)
        assert stored is not None
        assert stored.bundle.actions == bundle.actions

    asyncio.run(scenario())


def test_same_root_driver_is_rejected_while_first_owns_fake_execution(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "same-root"
        first, _snapshot, _bundle, plan = fixture(root)
        second = OfflineRunDriver(root, fixture_test_only=True)
        gate = asyncio.Event()
        adapter = SignalingFake(scenario="SUCCESS", execution_gate=gate)
        running = asyncio.create_task(first.run(plan, adapter, authorizer=allow_action))
        await asyncio.wait_for(adapter.started.wait(), timeout=5)
        competing = FakeProviderAdapter(fixture_test_only=True)
        with pytest.raises(DriverBusyError):
            await second.run(plan, competing, authorizer=allow_action)
        assert competing.effect_calls == 0
        gate.set()
        assert (await running).status == "RECEIVED"

    asyncio.run(scenario())


def test_same_root_process_owner_rejects_competing_process_before_provider_work(
    tmp_path: Path,
) -> None:
    root = tmp_path / "same-root-process"
    _driver, _snapshot, _bundle, plan = fixture(root)
    (root / "fixture-plan.json").write_text(plan.model_dump_json(), encoding="ascii")
    environment = {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }
    owner = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).with_name("offline_run_graph_crash_worker.py")),
            str(root),
            "owner_hold",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        deadline = time.monotonic() + 5
        while not (root / "owner-ready").exists() and owner.poll() is None:
            if time.monotonic() >= deadline:
                raise TimeoutError("owner process did not reach the provider boundary")
            time.sleep(0.01)
        assert (root / "owner-ready").exists()
        competing = _crash_child(root, "lock_probe")
        assert competing.returncode == 0
        assert competing.stdout.strip() == "BUSY"
        assert _measurement(root)["calls"] == 1
    finally:
        (root / "owner-release").write_text("release", encoding="ascii")
        try:
            owner_output, owner_error = owner.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            owner.kill()
            owner_output, owner_error = owner.communicate(timeout=5)
            raise AssertionError((owner_output, owner_error))
    assert owner.returncode == 0, (owner.returncode, owner_output, owner_error)
    assert owner_output.strip() == "RECEIVED"
    assert _measurement(root)["calls"] == 1


def test_caller_cancellation_drains_owned_adapter_and_preserves_receipt(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "caller-cancel"
        driver, _snapshot, _bundle, plan = fixture(root)
        adapter = SignalingFake(scenario="SUCCESS", execution_gate=asyncio.Event())
        running = asyncio.create_task(driver.run(plan, adapter, authorizer=allow_action))
        await asyncio.wait_for(adapter.started.wait(), timeout=5)
        running.cancel()
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, timeout=5)
        reopened = OfflineRunDriver(root, fixture_test_only=True)
        replay = await reopened.run(plan, adapter=None)
        assert replay.receipt is not None
        assert replay.receipt.response.exchange.result is not None
        assert replay.receipt.response.exchange.result.outcome == "CANCELLED"
        assert adapter.effect_calls == 0

    asyncio.run(scenario())


def test_caller_cancellation_waits_for_offloaded_sqlite_write_and_keeps_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        root = tmp_path / "threaded-cancel"
        driver, _snapshot, _bundle, plan = fixture(root)
        competitor = OfflineRunDriver(root, fixture_test_only=True)
        entered = ThreadEvent()
        release = ThreadEvent()
        original = SQLiteProviderInvocationStore.record_response

        def blocked_record(
            store: SQLiteProviderInvocationStore,
            key: ProviderInvocationKey,
            response: ProviderAdapterResult,
        ) -> ProviderInvocationReceipt:
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test did not release the owned SQLite write")
            return original(store, key, response)

        monkeypatch.setattr(SQLiteProviderInvocationStore, "record_response", blocked_record)
        adapter = FakeProviderAdapter(fixture_test_only=True)
        running = asyncio.create_task(driver.run(plan, adapter, authorizer=allow_action))
        assert await asyncio.to_thread(entered.wait, 5)
        running.cancel()
        running.cancel()
        assert not running.done()
        with pytest.raises(DriverBusyError):
            await competitor.run(plan, adapter=None)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(running, timeout=5)

        replay = await competitor.run(plan, adapter=None)
        assert replay.receipt is not None
        assert adapter.effect_calls == 1

    asyncio.run(scenario())


def test_multi_attempt_and_terminal_fixtures_are_rejected_before_dispatch(tmp_path: Path) -> None:
    async def scenario() -> None:
        driver, _snapshot, bundle, plan = fixture(tmp_path / "multi-attempt")
        second_step = StepRecord(
            step_id="step.offline.second",
            scope=bundle.run.scope,
            description="Unsupported second Attempt",
            agent_id=bundle.attempts[0].agent_id,
            created_at=NOW,
            updated_at=NOW,
        )
        data = bundle.model_dump(mode="python")
        first_attempt = data["attempts"][0]
        data["steps"] = (
            data["steps"][0] | {"state": "CANCELLED", "finished_at": NOW},
            second_step,
        )
        data["attempts"] = (first_attempt | {"outcome": "CANCELLED", "finished_at": NOW},)
        driver.execution_store.write_run_bundle(
            ExecutionWriteRequest(
                write_id="write.second-step",
                bundle=ExecutionBundle.model_validate(data),
                expected_revision=1,
            )
        )
        data["attempts"] = (
            *data["attempts"],
            first_attempt
            | {
                "attempt_id": "attempt.offline.second",
                "step_id": second_step.step_id,
            },
        )
        driver.execution_store.write_run_bundle(
            ExecutionWriteRequest(
                write_id="write.multi-attempt",
                bundle=ExecutionBundle.model_validate(data),
                expected_revision=2,
            )
        )
        adapter = FakeProviderAdapter(fixture_test_only=True)
        with pytest.raises(UnsupportedFixtureState, match="exactly one"):
            await driver.run(plan, adapter, authorizer=allow_action)
        assert adapter.effect_calls == 0
        assert driver.invocation_store.get_invocation(plan.key) is None

        terminal_driver, _snapshot, terminal_bundle, terminal_plan = fixture(
            tmp_path / "terminal-step"
        )
        terminal_data = terminal_bundle.model_dump(mode="python")
        terminal_data["steps"] = (
            terminal_data["steps"][0] | {"state": "CANCELLED", "finished_at": NOW},
        )
        terminal_data["attempts"] = (
            terminal_data["attempts"][0] | {"outcome": "CANCELLED", "finished_at": NOW},
        )
        terminal = ExecutionBundle.model_validate(terminal_data)
        terminal_driver.execution_store.write_run_bundle(
            ExecutionWriteRequest(
                write_id="write.terminal-step",
                bundle=terminal,
                expected_revision=1,
            )
        )
        terminal_adapter = FakeProviderAdapter(fixture_test_only=True)
        with pytest.raises(UnsupportedFixtureState, match="terminal or finished Step"):
            await terminal_driver.run(terminal_plan, terminal_adapter, authorizer=allow_action)
        assert terminal_adapter.effect_calls == 0

    asyncio.run(scenario())


@pytest.mark.parametrize("edit", ["terminal_step", "unrelated_revision"])
def test_dispatch_rechecks_current_run_revision_before_marking_dispatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / edit)
        original_register = driver.invocation_store.register_invocation

        def register_then_edit_run(value: ProviderInvocationPlan) -> ProviderInvocationRecord:
            record = original_register(value)
            latest = driver.execution_store.get_run_bundle(plan.request.scope)
            assert latest is not None
            data = latest.bundle.model_dump(mode="python")
            if edit == "terminal_step":
                data["steps"] = (data["steps"][0] | {"state": "COMPLETED", "finished_at": NOW},)
            else:
                data["task"]["goal"] = "concurrent unrelated edit"
            changed = ExecutionBundle.model_validate(data)
            driver.execution_store.write_run_bundle(
                ExecutionWriteRequest(
                    write_id=f"write.{edit}",
                    bundle=changed,
                    expected_revision=latest.storage_revision,
                )
            )
            return record

        monkeypatch.setattr(driver.invocation_store, "register_invocation", register_then_edit_run)
        adapter = SignalingFake(scenario="SUCCESS")
        with pytest.raises(
            OfflineRunInconsistent, match="Run head changed before provider dispatch"
        ):
            await driver.run(plan, adapter, authorizer=allow_action)

        assert not adapter.started.is_set()
        assert adapter.effect_calls == 0
        record = driver.invocation_store.get_invocation(plan.key)
        assert record is not None
        assert record.phase == "PLANNED"
        assert record.dispatched_at is None
        assert record.receipt is None
        current = driver.execution_store.get_run_bundle(plan.request.scope)
        assert current is not None and current.storage_revision == 2
        assert current.bundle.run.checkpoint_ref is None
        if edit == "terminal_step":
            assert current.bundle.steps[0].state == "COMPLETED"
            assert current.bundle.steps[0].finished_at == NOW
        else:
            assert current.bundle.task.goal == "concurrent unrelated edit"

    asyncio.run(scenario())


def test_invalid_or_stale_run_projection_is_blocked_before_replay(tmp_path: Path) -> None:
    async def scenario() -> None:
        root = tmp_path / "projection-conflict"
        driver, _snapshot, _bundle, plan = fixture(root)
        adapter = FakeProviderAdapter(fixture_test_only=True)
        first = await driver.run(plan, adapter, authorizer=allow_action)
        latest = driver.execution_store.get_run_bundle(plan.request.scope)
        assert latest is not None
        data = latest.bundle.model_dump(mode="python")
        data["run"]["checkpoint_ref"] = "not-a-checkpoint.reference"
        changed = ExecutionBundle.model_validate(data)
        driver.execution_store.write_run_bundle(
            ExecutionWriteRequest(
                write_id="write.bad-checkpoint-ref",
                bundle=changed,
                expected_revision=latest.storage_revision,
            )
        )
        current = driver.execution_store.get_run_bundle(plan.request.scope)
        assert current is not None
        with pytest.raises(OfflineRunInconsistent, match="invalid prefix"):
            await driver.run(plan, adapter=None)
        assert adapter.effect_calls == 1
        assert driver.execution_store.get_run_bundle(plan.request.scope) == current
        assert first.receipt is not None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("channel", "value", "message"),
    [
        ("unexpected", "untrusted", "unsupported state field"),
        ("plan_digest", "0" * 64, "complete plan"),
    ],
)
def test_tampered_checkpoint_channels_block_replay_and_projection(
    tmp_path: Path, channel: str, value: str, message: str
) -> None:
    async def scenario() -> None:
        root = tmp_path / channel
        driver, _snapshot, _bundle, plan = fixture(root)
        adapter = FakeProviderAdapter(fixture_test_only=True)
        first = await driver.run(plan, adapter, authorizer=allow_action)
        assert first.graph_checkpoint_id is not None
        await _rewrite_latest_checkpoint_channel(root / "graph.sqlite", plan, channel, value)
        before = driver.execution_store.get_run_bundle(plan.request.scope)
        assert before is not None

        with pytest.raises(OfflineRunInconsistent, match=message):
            await driver.run(plan, adapter=None)

        after = driver.execution_store.get_run_bundle(plan.request.scope)
        assert after == before
        assert adapter.effect_calls == 1

    asyncio.run(scenario())


def test_stale_projection_cas_preserves_concurrent_bundle_edit_without_retrying_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / "stale-cas")
        adapter = FakeProviderAdapter(fixture_test_only=True)
        original = driver.execution_store.write_run_bundle
        projection_requests: list[ExecutionWriteRequest] = []

        def concurrent_edit(request: ExecutionWriteRequest) -> Any:
            if request.write_id.startswith("gp."):
                projection_requests.append(request)
                latest = driver.execution_store.get_run_bundle(plan.request.scope)
                assert latest is not None
                data = latest.bundle.model_dump(mode="python")
                data["task"]["goal"] = "concurrent fixture edit"
                updated = ExecutionBundle.model_validate(data)
                original(
                    ExecutionWriteRequest(
                        write_id="write.concurrent-edit",
                        bundle=updated,
                        expected_revision=latest.storage_revision,
                    )
                )
            return original(request)

        monkeypatch.setattr(driver.execution_store, "write_run_bundle", concurrent_edit)
        with pytest.raises(OfflineRunInconsistent, match="compare-and-swap"):
            await driver.run(plan, adapter, authorizer=allow_action)
        head = driver.execution_store.get_run_bundle(plan.request.scope)
        assert head is not None
        assert head.storage_revision == 2
        assert head.bundle.task.goal == "concurrent fixture edit"
        assert head.bundle.run.checkpoint_ref is None
        assert len(projection_requests) == 1
        first_request = projection_requests[0]
        assert first_request.expected_revision == 1
        assert first_request.bundle.task.goal == "Exercise the offline graph bridge"

        with pytest.raises(OfflineRunInconsistent, match="Run head changed"):
            await driver.run(plan, adapter=None)
        assert len(projection_requests) == 1
        assert adapter.effect_calls == 1
        head = driver.execution_store.get_run_bundle(plan.request.scope)
        assert head is not None and head.bundle.task.goal == "concurrent fixture edit"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("stage", "initial_phase", "initial_calls", "initial_effects", "recovery_status"),
    [
        ("register_before", None, 0, 0, "RECEIVED"),
        ("register_after", "PLANNED", 0, 0, "RECEIVED"),
        ("dispatch_before", "PLANNED", 0, 0, "RECEIVED"),
        ("dispatch_after", "DISPATCHED", 0, 0, "NEEDS_RECONCILIATION"),
        ("adapter_before", "DISPATCHED", 1, 0, "NEEDS_RECONCILIATION"),
        ("adapter_after", "DISPATCHED", 1, 1, "NEEDS_RECONCILIATION"),
        ("response_before", "DISPATCHED", 1, 1, "NEEDS_RECONCILIATION"),
        ("response_after", "RECEIVED", 1, 1, "RECEIVED"),
        ("checkpoint_before", "RECEIVED", 1, 1, "RECEIVED"),
        ("pending_write_after", "RECEIVED", 1, 1, "RECEIVED"),
        ("checkpoint_after", "RECEIVED", 1, 1, "RECEIVED"),
        ("projection_before", "RECEIVED", 1, 1, "RECEIVED"),
        ("projection_after", "RECEIVED", 1, 1, "RECEIVED"),
    ],
)
def test_process_crash_matrix_uses_real_commit_boundaries(
    tmp_path: Path,
    stage: str,
    initial_phase: str | None,
    initial_calls: int,
    initial_effects: int,
    recovery_status: str,
) -> None:
    root = tmp_path / stage
    _driver, _snapshot, _bundle, plan = fixture(root)
    (root / "fixture-plan.json").write_text(plan.model_dump_json(), encoding="ascii")
    child = _crash_child(root, stage)
    expected_exit = 72 if stage == "pending_write_after" else None
    assert child.returncode in ({expected_exit} if expected_exit else {70, 71}), (
        stage,
        child.returncode,
        child.stdout,
        child.stderr,
    )

    driver = OfflineRunDriver(root, fixture_test_only=True)
    record = driver.invocation_store.get_invocation(plan.key)
    assert (None if record is None else record.phase) == initial_phase
    ledger = _measurement(root)
    assert ledger["calls"] == initial_calls
    assert ledger["effect_count"] == initial_effects
    if stage == "adapter_after":
        assert ledger["observations"] == 1
        assert ledger["response"] is not None
    if stage == "adapter_before":
        assert ledger["observations"] == 0
    raw = asyncio.run(_latest_checkpoint(root / "graph.sqlite", plan))
    if stage == "checkpoint_before":
        assert raw is not None
        assert "status" not in raw["channels"]
        pending = {channel: value for _, channel, value in raw["pending_writes"]}
        assert pending["status"] == "RECEIVED"
        record = _read_record(root, plan)
        assert record.receipt is not None
        assert pending["receipt_fingerprint"] == record.receipt.fingerprint
    if stage == "pending_write_after":
        assert raw is not None
        assert "status" not in raw["channels"]
        pending = {channel: value for _, channel, value in raw["pending_writes"]}
        assert pending["status"] == "RECEIVED"
        record = _read_record(root, plan)
        assert record.receipt is not None
        assert pending["receipt_fingerprint"] == record.receipt.fingerprint
    if stage == "checkpoint_after":
        assert raw is not None
        assert raw["channels"]["status"] == "RECEIVED"
        assert not raw["pending_writes"]
    if stage == "projection_after":
        stored = driver.execution_store.get_run_bundle(plan.request.scope)
        assert stored is not None and stored.bundle.run.checkpoint_ref is not None
    if stage == "projection_before":
        stored = driver.execution_store.get_run_bundle(plan.request.scope)
        assert stored is not None and stored.bundle.run.checkpoint_ref is None

    recovery = _crash_child(root, "recover")
    assert recovery.returncode == 0, (stage, recovery.stdout, recovery.stderr)
    assert recovery.stdout.strip() == recovery_status
    after = _measurement(root)
    expected_calls = (
        1 if stage in {"register_before", "register_after", "dispatch_before"} else initial_calls
    )
    assert after["calls"] == expected_calls
    expected_effects = (
        1 if stage in {"register_before", "register_after", "dispatch_before"} else initial_effects
    )
    assert after["effect_count"] == expected_effects

    recovered = OfflineRunDriver(root, fixture_test_only=True)
    final = recovered.execution_store.get_run_bundle(plan.request.scope)
    assert final is not None
    if recovery_status == "RECEIVED":
        assert final.storage_revision == 2
        assert final.bundle.run.checkpoint_ref is not None
    else:
        assert final.storage_revision == 1
        assert final.bundle.run.checkpoint_ref is None
        before_replay = _checkpoint_count(root / "graph.sqlite", plan)
        repeated = _crash_child(root, "recover")
        assert repeated.returncode == 0
        assert repeated.stdout.strip() == "NEEDS_RECONCILIATION"
        assert _measurement(root)["calls"] == expected_calls
        assert _checkpoint_count(root / "graph.sqlite", plan) == before_replay


def test_pending_node_output_requires_exact_current_receipt_before_resume(tmp_path: Path) -> None:
    for mode in ("missing", "conflicting"):
        root = tmp_path / f"pending-{mode}"
        _driver, snapshot, bundle, plan = fixture(root)
        (root / "fixture-plan.json").write_text(plan.model_dump_json(), encoding="ascii")
        child = _crash_child(root, "pending_write_after")
        assert child.returncode == 72
        raw = asyncio.run(_latest_checkpoint(root / "graph.sqlite", plan))
        assert raw is not None and "status" not in raw["channels"]
        assert any(channel == "receipt_fingerprint" for _, channel, _ in raw["pending_writes"])

        record = _read_record(root, plan)
        assert record.receipt is not None and record.dispatched_at is not None
        if mode == "missing":
            replacement = ProviderInvocationRecord(
                plan=record.plan,
                registered_at=record.registered_at,
                phase="DISPATCHED",
                dispatched_at=record.dispatched_at,
            )
        else:
            other = FakeProviderAdapter(fixture_test_only=True, scenario="UNKNOWN_OUTCOME")
            response = asyncio.run(
                other.execute(plan.request, snapshot, bundle.attempts[0], actions=plan.actions)
            )
            changed_receipt = ProviderInvocationReceipt(
                plan=plan,
                response=response,
                received_at=record.receipt.received_at,
            )
            replacement = ProviderInvocationRecord(
                plan=record.plan,
                registered_at=record.registered_at,
                phase="RECEIVED",
                dispatched_at=record.dispatched_at,
                receipt=changed_receipt,
            )
        _replace_invocation_record(root, plan, replacement)

        driver = OfflineRunDriver(root, fixture_test_only=True)
        adapter = FakeProviderAdapter(fixture_test_only=True)
        with pytest.raises(OfflineRunInconsistent, match="receipt claim"):
            asyncio.run(driver.run(plan, adapter))
        assert adapter.effect_calls == 0
        stored = driver.execution_store.get_run_bundle(plan.request.scope)
        assert stored is not None and stored.bundle.run.checkpoint_ref is None


def test_tracing_is_disabled_for_owned_graph_and_outer_context_is_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class TracingFake(SignalingFake):
        traced_during_execute: bool | str = True

        async def execute(self, *args: Any, **kwargs: Any) -> ProviderAdapterResult:
            self.traced_during_execute = tracing_is_enabled()
            return await super().execute(*args, **kwargs)

    async def scenario() -> None:
        driver, _snapshot, _bundle, plan = fixture(tmp_path / "tracing")
        adapter = TracingFake(scenario="SUCCESS")
        blocked: list[str] = []

        def reject_httpx(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            blocked.append("httpx")
            raise AssertionError("tracing attempted an external HTTP request")

        monkeypatch.setattr(httpx.Client, "send", reject_httpx)
        monkeypatch.setattr(httpx.AsyncClient, "send", reject_httpx)
        monkeypatch.setattr(requests.Session, "send", reject_httpx)
        monkeypatch.setenv("LANGSMITH_TRACING", "true")
        monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
        monkeypatch.setenv("LANGSMITH_API_KEY", "fixture-only-not-a-credential")
        monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:1")
        with tracing_context(enabled=True, parent=False):
            assert tracing_is_enabled() is True
            observation = await driver.run(plan, adapter, authorizer=allow_action)
            assert tracing_is_enabled() is True
        assert observation.status == "RECEIVED"
        assert adapter.traced_during_execute is False
        assert blocked == []

    asyncio.run(scenario())


def test_constructor_requires_explicit_existing_directory_and_fixture_gate(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="fixture_test_only=True"):
        OfflineRunDriver(tmp_path, fixture_test_only=False)
    with pytest.raises(ValueError, match="existing directory"):
        OfflineRunDriver(tmp_path / "missing", fixture_test_only=True)
    file_path = tmp_path / "not-a-directory"
    file_path.write_text("fixture", encoding="ascii")
    with pytest.raises(ValueError, match="existing directory"):
        OfflineRunDriver(file_path, fixture_test_only=True)


@pytest.mark.parametrize("root_name", ["state%2ffixture", "state?mode=rw", "state#fragment"])
def test_literal_uri_characters_in_state_directory_reopen_without_redirected_files(
    tmp_path: Path, root_name: str
) -> None:
    root = tmp_path / root_name
    root.mkdir()

    first = OfflineRunDriver(root, fixture_test_only=True)
    assert first.state_directory == root.resolve()
    expected_names = {
        ".agent-harness-offline-run.lock",
        "configuration.sqlite",
        "execution.sqlite",
        "graph.sqlite",
        "invocations.sqlite",
    }
    assert expected_names.issubset({path.name for path in root.iterdir()})

    reopened = OfflineRunDriver(root, fixture_test_only=True)
    assert reopened.state_directory == root.resolve()
    assert expected_names.issubset({path.name for path in root.iterdir()})
    assert not (tmp_path / "state").exists()


def test_foreign_fixed_database_is_rejected_without_mutation(tmp_path: Path) -> None:
    root = tmp_path / "foreign"
    root.mkdir()
    foreign = root / "execution.sqlite"
    with _RAW_SQLITE_CONNECT(foreign) as connection:
        connection.execute("CREATE TABLE foreign_state (value TEXT)")
    before = foreign.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        OfflineRunDriver(root, fixture_test_only=True)
    assert foreign.read_bytes() == before
    assert not (root / "configuration.sqlite").exists()


def test_foreign_graph_format_and_modified_owned_graph_fail_closed(tmp_path: Path) -> None:
    root = tmp_path / "foreign-graph"
    root.mkdir()
    graph = root / "graph.sqlite"
    with _RAW_SQLITE_CONNECT(graph) as connection:
        connection.execute("CREATE TABLE foreign_state (value TEXT)")
    before = graph.read_bytes()
    with pytest.raises(UnsupportedStorageFormat):
        OfflineRunDriver(root, fixture_test_only=True)
    assert graph.read_bytes() == before
    assert not (root / "configuration.sqlite").exists()

    owned_root = tmp_path / "modified-owned-graph"
    owned_root.mkdir()
    owned_driver = OfflineRunDriver(owned_root, fixture_test_only=True)
    del owned_driver
    with _RAW_SQLITE_CONNECT(owned_root / "graph.sqlite") as connection:
        connection.execute("CREATE TABLE unexpected (value TEXT)")
    with pytest.raises(UnsupportedStorageFormat):
        OfflineRunDriver(owned_root, fixture_test_only=True)


async def _latest_checkpoint(path: Path, plan: ProviderInvocationPlan) -> dict[str, Any] | None:
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        snapshot = await saver.aget_tuple(_graph_config(plan.key))
        if snapshot is None:
            return None
        return {
            "checkpoint_id": snapshot.config["configurable"]["checkpoint_id"],
            "channels": dict(snapshot.checkpoint["channel_values"]),
            "pending_writes": tuple(snapshot.pending_writes or ()),
        }


async def _rewrite_latest_checkpoint_channel(
    path: Path, plan: ProviderInvocationPlan, channel: str, value: object
) -> None:
    async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
        snapshot = await saver.aget_tuple(_graph_config(plan.key))
        assert snapshot is not None
        checkpoint = cast(dict[str, Any], dict(snapshot.checkpoint))
        channel_values = dict(cast(dict[str, Any], checkpoint["channel_values"]))
        channel_values[channel] = value
        checkpoint["channel_values"] = channel_values
        config = snapshot.parent_config or _graph_config(plan.key)
        await saver.aput(
            config,
            cast(Any, checkpoint),
            cast(Any, snapshot.metadata),
            cast(Any, checkpoint["channel_versions"]),
        )


def _graph_config(key: ProviderInvocationKey) -> RunnableConfig:
    from agent_harness.core.offline_run import _graph_config as internal_graph_config

    return internal_graph_config(key)


def _checkpoint_count(path: Path, plan: ProviderInvocationPlan) -> int:
    config = _graph_config(plan.key)["configurable"]
    with _RAW_SQLITE_CONNECT(path) as connection:
        return int(
            connection.execute(
                "SELECT COUNT(*) FROM checkpoints WHERE thread_id=? AND checkpoint_ns=?",
                (config["thread_id"], config["checkpoint_ns"]),
            ).fetchone()[0]
        )


def _crash_child(root: Path, stage: str) -> subprocess.CompletedProcess[str]:
    environment = {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }
    return subprocess.run(
        [
            sys.executable,
            str(Path(__file__).with_name("offline_run_graph_crash_worker.py")),
            str(root),
            stage,
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
        env=environment,
    )


def _measurement(root: Path) -> dict[str, Any]:
    with _RAW_SQLITE_CONNECT(root / "measurement.sqlite") as connection:
        calls = connection.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
        latest = connection.execute(
            "SELECT response_json, effect_count FROM observations ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return {
        "calls": int(calls),
        "observations": 0 if latest is None else 1,
        "response": None if latest is None else json.loads(latest[0]),
        "effect_count": 0 if latest is None else int(latest[1]),
    }


def _read_record(root: Path, plan: ProviderInvocationPlan) -> ProviderInvocationRecord:
    driver = OfflineRunDriver(root, fixture_test_only=True)
    record = driver.invocation_store.get_invocation(plan.key)
    assert record is not None
    return record


def _replace_invocation_record(
    root: Path,
    plan: ProviderInvocationPlan,
    record: ProviderInvocationRecord,
) -> None:
    digest = None if record.receipt is None else record.receipt.fingerprint
    with _RAW_SQLITE_CONNECT(root / "invocations.sqlite") as connection:
        connection.execute(
            "UPDATE invocations SET record_json=?, receipt_digest=? "
            "WHERE project_id=? AND task_id=? AND run_id=? AND attempt_id=?",
            (
                record.model_dump_json(),
                digest,
                plan.key.scope.project_id,
                plan.key.scope.task_id,
                plan.key.scope.run_id,
                plan.key.attempt_id,
            ),
        )
        connection.commit()
