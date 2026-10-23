"""Offline behavior tests for the explicitly opted-in fake provider."""

import asyncio
from datetime import UTC, datetime
from typing import cast

import pytest
from pydantic import ValidationError

from agent_harness.contracts.configuration import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
)
from agent_harness.contracts.execution import ActionIntent, AttemptRecord, RunScope
from agent_harness.contracts.providers import (
    ProviderErrorKind,
    ProviderExecutionRequest,
    ProviderIdentity,
    ProviderTerminalPayload,
)
from agent_harness.providers import (
    ActionPolicyDecision,
    FakeProviderAdapter,
    FakeScenario,
    ProviderAdapterResult,
)

NOW = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)
SCOPE = RunScope(project_id="project.fixture", task_id="task.fixture", run_id="run.fixture")


def make_snapshot() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=SCOPE.project_id,
        config_revision=1,
        name="Fixture project",
        workspace_ref="workspace:fixture",
        project_type="test",
        enabled_role_ids=("role.fixture",),
        enabled_agent_ids=("agent.fixture",),
    )
    role = RoleDefinition(role_id="role.fixture", revision=1, name="Fixture role")
    agent = AgentDefinition(
        agent_id="agent.fixture",
        revision=1,
        name="Fixture agent",
        role_id=role.role_id,
        role_revision=1,
        provider_id="provider.fake",
        profile_id="profile.fixture",
    )
    profile = AccountProfile(
        profile_id=agent.profile_id,
        revision=1,
        name="Fixture profile",
        provider_id=agent.provider_id,
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.fixture",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.fixture", revision=1, text="Opaque fixture instructions"
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_request(adapter: FakeProviderAdapter, **changes: object) -> ProviderExecutionRequest:
    values: dict[str, object] = {
        "request_id": "request.fixture",
        "snapshot_id": "snapshot.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "attempt_id": "attempt.fixture",
        "agent_id": "agent.fixture",
        "profile_id": "profile.fixture",
        "provider": adapter.identity,
        "instructions": "opaque user text: \u03c0\n  preserved",
        "workspace_ref": "workspace:fixture",
        "model_selection": "opaque:model-choice",
        "timeout_seconds": 1,
    }
    values.update(changes)
    return ProviderExecutionRequest.model_validate(values)


def make_attempt(**changes: object) -> AttemptRecord:
    values: dict[str, object] = {
        "attempt_id": "attempt.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "agent_id": "agent.fixture",
        "provider_id": "provider.fake",
        "profile_id": "profile.fixture",
        "attempt_number": 1,
        "outcome": "PENDING",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return AttemptRecord.model_validate(values)


def make_action(**changes: object) -> ActionIntent:
    values: dict[str, object] = {
        "action_id": "action.fixture",
        "scope": SCOPE,
        "step_id": "step.fixture",
        "attempt_id": "attempt.fixture",
        "agent_id": "agent.fixture",
        "snapshot_id": "snapshot.fixture",
        "operation": "write_fixture",
        "target": "fixture://local-state",
        "arguments_json": '{"value":"test"}',
    }
    values.update(changes)
    return ActionIntent.model_validate(values)


def opted_in(
    *, scenario: FakeScenario = "SUCCESS", execution_gate: asyncio.Event | None = None
) -> FakeProviderAdapter:
    return FakeProviderAdapter(
        fixture_test_only=True, scenario=scenario, execution_gate=execution_gate
    )


def test_requires_explicit_test_opt_in_and_declares_only_fake_test_capability() -> None:
    with pytest.raises(ValueError, match="fixture_test_only=True"):
        FakeProviderAdapter()
    adapter = opted_in()
    assert adapter.identity.provider_id == "provider.fake"
    assert adapter.identity.adapter_id == "adapter.fake"
    assert all(
        item.evidence and item.evidence.test_only for item in adapter.capabilities.capabilities
    )


def test_rejects_unknown_fixture_scenario_values() -> None:
    with pytest.raises(ValueError, match="supported fake fixture scenario"):
        FakeProviderAdapter(fixture_test_only=True, scenario=cast(FakeScenario, "CODEX"))


@pytest.mark.asyncio
async def test_scenario_cannot_be_mutated_after_construction() -> None:
    adapter = opted_in()
    with pytest.raises(AttributeError):
        setattr(adapter, "scenario", "INVALID")

    result = await adapter.execute(make_request(adapter), make_snapshot(), make_attempt())
    assert result.exchange.result and result.exchange.result.outcome == "SUCCEEDED"
    assert adapter.scenario == "SUCCESS"


@pytest.mark.asyncio
async def test_success_is_correlated_roundtrippable_and_does_not_claim_task_completion() -> None:
    adapter = opted_in()
    result = await adapter.execute(make_request(adapter), make_snapshot(), make_attempt())
    exchange = result.exchange
    assert exchange.result is not None
    assert exchange.result.outcome == "SUCCEEDED"
    assert exchange.result.effects == "NONE"
    assert exchange.result.started_at is not None and exchange.result.finished_at is not None
    assert [event.sequence for event in exchange.events] == [0, 1]
    assert isinstance(exchange.events[-1].payload, ProviderTerminalPayload)
    assert exchange.events[-1].payload.outcome == "SUCCEEDED"
    assert ProviderAdapterResult.model_validate_json(result.model_dump_json()) == result
    assert "COMPLETED" not in exchange.model_dump_json()
    assert "opaque user text: \u03c0\n  preserved" == exchange.request.instructions


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "outcome", "error"),
    [
        ("AUTHENTICATION", "FAILED", "AUTHENTICATION"),
        ("VERIFIED_QUOTA", "FAILED", "VERIFIED_QUOTA"),
        ("TRANSIENT_FAILURE", "FAILED", "TRANSIENT_FAILURE"),
        ("TIMEOUT", "FAILED", "TIMEOUT"),
        ("CANCELLATION", "CANCELLED", "CANCELLATION"),
        ("UNKNOWN_OUTCOME", "UNKNOWN", "UNKNOWN_OUTCOME"),
    ],
)
async def test_fixture_failure_scenarios_keep_distinct_contract_facts(
    scenario: FakeScenario,
    outcome: str,
    error: ProviderErrorKind,
) -> None:
    adapter = opted_in(scenario=scenario)
    result = await adapter.execute(make_request(adapter), make_snapshot(), make_attempt())
    value = result.exchange.result
    assert value is not None
    assert (value.outcome, value.error.kind if value.error else None) == (outcome, error)
    assert isinstance(result.exchange.events[-1].payload, ProviderTerminalPayload)
    assert result.exchange.events[-1].payload.outcome == outcome
    if scenario in {"AUTHENTICATION", "VERIFIED_QUOTA"}:
        assert value.started_at is None
    if scenario == "UNKNOWN_OUTCOME":
        assert value.finished_at is None and value.effects == "UNKNOWN"
        assert value.process_terminated is None
    if scenario == "VERIFIED_QUOTA":
        assert value.quota is not None
        assert value.quota.availability == "EXHAUSTED"
        assert value.quota.billing == "UNKNOWN"
        assert value.quota.billing_evidence is None


@pytest.mark.asyncio
async def test_invalid_lineage_or_unsupported_capability_has_no_effect() -> None:
    adapter = opted_in()
    wrong = make_request(adapter, workspace_ref="workspace:other")
    result = await adapter.execute(wrong, make_snapshot(), make_attempt(), actions=(make_action(),))
    assert result.exchange.result and result.exchange.result.error
    assert result.exchange.result.error.kind == "INVALID_REQUEST"
    assert adapter.effect_calls == 0

    unsupported = make_request(adapter, required_capability_ids=("actions.live_write",))
    result = await adapter.execute(
        unsupported, make_snapshot(), make_attempt(), actions=(make_action(),)
    )
    assert result.exchange.result and result.exchange.result.error
    assert result.exchange.result.error.kind == "UNSUPPORTED_CAPABILITY"
    assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_default_policy_denies_before_effect_and_policy_exception_denies() -> None:
    adapter = opted_in()
    request = make_request(adapter)
    denied = await adapter.execute(
        request, make_snapshot(), make_attempt(), actions=(make_action(),)
    )
    assert denied.exchange.result and denied.exchange.result.outcome == "FAILED"
    assert denied.actions[0].outcome == "FAILED"
    assert denied.actions[0].dispatched_at is None
    assert denied.policy_denials == ("POLICY_ABSENT",)
    assert adapter.effect_calls == 0

    async def broken_policy(_: ActionIntent) -> ActionPolicyDecision:
        raise RuntimeError("policy unavailable")

    failed = await adapter.execute(
        request, make_snapshot(), make_attempt(), authorizer=broken_policy, actions=(make_action(),)
    )
    assert failed.exchange.result and failed.exchange.result.outcome == "FAILED"
    assert failed.policy_denials == ("POLICY_ERROR",)
    assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_policy_is_checked_freshly_for_each_action_and_revocation_stops_effects() -> None:
    adapter = opted_in()
    request = make_request(adapter)
    actions = (
        make_action(),
        make_action(action_id="action.second", target="fixture://second"),
    )
    calls: list[str] = []

    async def revoke_after_first(intent: ActionIntent) -> ActionPolicyDecision:
        calls.append(intent.action_id)
        return ActionPolicyDecision(allowed=len(calls) == 1, reason="live decision")

    result = await adapter.execute(
        request, make_snapshot(), make_attempt(), authorizer=revoke_after_first, actions=actions
    )
    assert calls == ["action.fixture", "action.second"]
    assert [record.outcome for record in result.actions] == ["SUCCEEDED", "FAILED"]
    assert adapter.effect_calls == 1
    assert result.exchange.result and result.exchange.result.effects == "PARTIAL"


@pytest.mark.asyncio
async def test_approved_action_changes_only_internal_fake_state() -> None:
    adapter = opted_in()

    async def permit(_: ActionIntent) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="test approval")

    result = await adapter.execute(
        make_request(adapter),
        make_snapshot(),
        make_attempt(),
        authorizer=permit,
        actions=(make_action(),),
    )
    assert result.actions[0].outcome == "SUCCEEDED"
    assert result.exchange.result and result.exchange.result.effects == "COMPLETE"
    assert adapter.effect_calls == 1


@pytest.mark.asyncio
async def test_adapter_result_rejects_mismatched_action_records_and_duplicate_ids() -> None:
    adapter = opted_in()

    async def permit(_: ActionIntent) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="test approval")

    valid = await adapter.execute(
        make_request(adapter),
        make_snapshot(),
        make_attempt(),
        authorizer=permit,
        actions=(make_action(),),
    )
    payload = valid.model_dump(mode="json")
    payload["actions"][0]["intent"]["snapshot_id"] = "snapshot.other"
    with pytest.raises(ValidationError, match="match the exchange request"):
        ProviderAdapterResult.model_validate(payload)

    payload = valid.model_dump(mode="json")
    payload["actions"].append(payload["actions"][0])
    with pytest.raises(ValidationError, match="unique ActionIntent IDs"):
        ProviderAdapterResult.model_validate(payload)


@pytest.mark.asyncio
async def test_duplicate_action_ids_are_rejected_before_policy_or_effect() -> None:
    adapter = opted_in()
    calls = 0

    async def permit(_: ActionIntent) -> ActionPolicyDecision:
        nonlocal calls
        calls += 1
        return ActionPolicyDecision(allowed=True, reason="test approval")

    actions = (make_action(), make_action(target="fixture://duplicate"))
    result = await adapter.execute(
        make_request(adapter),
        make_snapshot(),
        make_attempt(),
        authorizer=permit,
        actions=actions,
    )
    assert result.exchange.result and result.exchange.result.error
    assert result.exchange.result.error.kind == "INVALID_REQUEST"
    assert result.actions == ()
    assert calls == 0
    assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_scope_mismatch_and_malformed_policy_decision_fail_closed() -> None:
    adapter = opted_in()
    request = make_request(adapter)
    mismatch = make_action(snapshot_id="snapshot.other")
    rejected = await adapter.execute(request, make_snapshot(), make_attempt(), actions=(mismatch,))
    assert rejected.exchange.result and rejected.exchange.result.error
    assert rejected.exchange.result.error.kind == "INVALID_REQUEST"

    async def malformed(_: ActionIntent) -> ActionPolicyDecision:
        return cast(ActionPolicyDecision, object())

    denied = await adapter.execute(
        request, make_snapshot(), make_attempt(), authorizer=malformed, actions=(make_action(),)
    )
    assert denied.actions[0].outcome == "FAILED"
    assert denied.policy_denials == ("POLICY_MALFORMED",)
    assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_event_driven_cancellation_before_start_and_during_gate_cleans_waiters() -> None:
    before = asyncio.Event()
    before.set()
    adapter = opted_in(execution_gate=asyncio.Event())
    result = await adapter.execute(
        make_request(adapter), make_snapshot(), make_attempt(), cancellation=before
    )
    assert result.exchange.result and result.exchange.result.outcome == "CANCELLED"
    assert result.exchange.result.started_at is None
    assert len(asyncio.all_tasks()) == 1

    gate = asyncio.Event()
    cancellation = asyncio.Event()
    adapter = opted_in(execution_gate=gate)
    task = asyncio.create_task(
        adapter.execute(
            make_request(adapter), make_snapshot(), make_attempt(), cancellation=cancellation
        )
    )
    await asyncio.sleep(0)
    cancellation.set()
    result = await asyncio.wait_for(task, timeout=1)
    assert result.exchange.result and result.exchange.result.outcome == "CANCELLED"
    assert len(asyncio.all_tasks()) == 1


@pytest.mark.asyncio
async def test_unset_cancellation_token_without_gate_does_not_block_success() -> None:
    adapter = opted_in()
    cancellation = asyncio.Event()
    result = await asyncio.wait_for(
        adapter.execute(
            make_request(adapter), make_snapshot(), make_attempt(), cancellation=cancellation
        ),
        timeout=0.2,
    )
    assert result.exchange.result and result.exchange.result.outcome == "SUCCEEDED"
    assert len(asyncio.all_tasks()) == 1


@pytest.mark.asyncio
async def test_cancellation_interrupts_waiting_policy_and_prevents_dispatch() -> None:
    adapter = opted_in()
    cancellation = asyncio.Event()
    policy_started = asyncio.Event()

    async def waiting_policy(_: ActionIntent) -> ActionPolicyDecision:
        policy_started.set()
        await asyncio.Event().wait()
        return ActionPolicyDecision(allowed=True, reason="unreachable")

    task = asyncio.create_task(
        adapter.execute(
            make_request(adapter),
            make_snapshot(),
            make_attempt(),
            cancellation=cancellation,
            authorizer=waiting_policy,
            actions=(make_action(),),
        )
    )
    await asyncio.wait_for(policy_started.wait(), timeout=1)
    cancellation.set()
    result = await asyncio.wait_for(task, timeout=1)
    assert result.exchange.result and result.exchange.result.outcome == "CANCELLED"
    assert result.actions[0].outcome == "CANCELLED"
    assert result.policy_denials == ("POLICY_CANCELLED",)
    assert adapter.effect_calls == 0
    assert len(asyncio.all_tasks()) == 1


@pytest.mark.asyncio
async def test_policy_cancellation_before_returning_approval_prevents_dispatch() -> None:
    adapter = opted_in()
    cancellation = asyncio.Event()

    async def cancel_before_approval(_: ActionIntent) -> ActionPolicyDecision:
        cancellation.set()
        return ActionPolicyDecision(allowed=True, reason="stale approval")

    result = await adapter.execute(
        make_request(adapter),
        make_snapshot(),
        make_attempt(),
        cancellation=cancellation,
        authorizer=cancel_before_approval,
        actions=(make_action(),),
    )
    assert result.exchange.result and result.exchange.result.outcome == "CANCELLED"
    assert result.actions[0].outcome == "CANCELLED"
    assert result.policy_denials == ("POLICY_CANCELLED",)
    assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_gate_timeout_respects_request_bound_and_caller_cancel_propagates_cleanly() -> None:
    adapter = opted_in(execution_gate=asyncio.Event())
    request = make_request(adapter, timeout_seconds=1)
    result = await asyncio.wait_for(
        adapter.execute(request, make_snapshot(), make_attempt()), timeout=2
    )
    assert result.exchange.result and result.exchange.result.error
    assert result.exchange.result.error.kind == "TIMEOUT"
    assert len(asyncio.all_tasks()) == 1


@pytest.mark.asyncio
async def test_async_policy_wait_is_bounded_by_the_same_request_deadline() -> None:
    adapter = opted_in()
    request = make_request(adapter, timeout_seconds=1)

    async def hanging_policy(_: ActionIntent) -> ActionPolicyDecision:
        await asyncio.Event().wait()
        return ActionPolicyDecision(allowed=True, reason="unreachable")

    result = await asyncio.wait_for(
        adapter.execute(
            request,
            make_snapshot(),
            make_attempt(),
            authorizer=hanging_policy,
            actions=(make_action(),),
        ),
        timeout=2,
    )
    assert result.exchange.result and result.exchange.result.error
    assert result.exchange.result.error.kind == "TIMEOUT"
    assert adapter.effect_calls == 0
    assert len(asyncio.all_tasks()) == 1

    adapter = opted_in(execution_gate=asyncio.Event())
    task = asyncio.create_task(
        adapter.execute(make_request(adapter), make_snapshot(), make_attempt())
    )
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=1)
    assert len(asyncio.all_tasks()) == 1


def test_policy_decision_model_rejects_non_boolean_permission() -> None:
    with pytest.raises(ValidationError):
        ActionPolicyDecision.model_validate({"allowed": "yes", "reason": "bad"})


def test_identity_is_explicitly_fake() -> None:
    assert FakeProviderAdapter.identity == ProviderIdentity(
        provider_id="provider.fake",
        adapter_id="adapter.fake",
        adapter_version="1.0.0-fixture.1",
    )
