"""Runtime consumption of the accepted fixture scenarios and action policy."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest
from test_fixture_authoring import build
from test_fixture_dispatch_lane import (
    OwnerThread,
    _wait_until,
    audit_observation,
    build_runtime,
    observations,
)
from test_fixture_preparation import _submit

from agent_harness.control_plane.fixture_cancellations import FixtureCancellationService
from agent_harness.core.fixture_scenario import FIXTURE_HOLD_SECONDS
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_restart import assess_fixture_restart
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.tasks import TaskKey


def _submit_scenario(rt: Any, scenario: str) -> tuple[str, Any]:
    spec = build(
        scenario=scenario,
        task_id=f"task.{scenario.lower()}",
        run_id=f"run.{scenario.lower()}",
    )
    rt.source.save_project_revision(spec.project, None)
    rt.source.save_snapshot(spec.snapshot)
    submission_id = f"submission.{scenario.lower()}"
    _submit(rt.root, rt.source, spec, submission_id)
    rt.submitted[submission_id] = spec
    return submission_id, spec


def _start_owner(rt: Any, monkeypatch: pytest.MonkeyPatch) -> OwnerThread:
    owner = OwnerThread(rt, monkeypatch)
    owner.start()
    owner.wait_running()
    return owner


def _stop_owner(owner: OwnerThread, name: str) -> None:
    owner.stop_command(name, seconds=30.0)
    assert owner.finish() == 0


def _assert_restart_settled(owner: OwnerThread, submission_id: str) -> None:
    lease = LocalOwnerLock(owner.rt.root).acquire()
    try:
        assessment = assess_fixture_restart(owner.resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert assessment.settled_submission_ids == (submission_id,)


def _facts(owner: OwnerThread, spec: Any) -> tuple[Any, Any, Any]:
    with owner.resources.preparer.prepare(
        f"submission.{spec.fixture_scenario.lower()}"
    ) as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        task = task_resources.tasks.get_task(
            TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        )
        bundle = task_resources.runs.get_run_bundle(spec.scope)
        invocation = task_resources.invocations.get_invocation(spec.invocation_plan.key)
    return task, bundle, invocation


def _request_cancel(owner: OwnerThread, submission_id: str, spec: Any) -> Any:
    service = FixtureCancellationService(
        owner.resources.submissions,
        owner.resources.cancellations,
        "runtime.prepare",
        fixture_test_only=True,
    )
    return service.request_cancellation(submission_id, spec.scope, "actor.scenario")


@pytest.mark.parametrize(
    ("scenario", "task_state", "outcome", "error_kind", "effects"),
    [
        ("SUCCESS", "COMPLETED", "SUCCEEDED", None, "COMPLETE"),
        ("PROVIDER_AUTH_ERROR", "FAILED", "FAILED", "AUTHENTICATION", "NONE"),
        ("UNSAFE_ACTION", "FAILED", "FAILED", "PROVIDER_FAILURE", "NONE"),
    ],
)
def test_installed_lane_executes_each_non_hold_spec_scenario_and_restart_accepts_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    task_state: str,
    outcome: str,
    error_kind: str | None,
    effects: str,
) -> None:
    rt = build_runtime(tmp_path)
    submission_id, spec = _submit_scenario(rt, scenario)
    owner = _start_owner(rt, monkeypatch)
    try:
        _wait_until(lambda: len(observations(owner.resources)) == 1)
        _stop_owner(owner, "command.stop.scenario")
        stored = observations(owner.resources)[0]
        claim = stored.observation.runner_observation
        assert claim.status == "CLOSED"
        assert claim.task_state == task_state
        assert audit_observation(owner.resources, stored.receipt.observation_id).support == (
            "JOURNAL_CLOSURE"
        )
        task, bundle, invocation = _facts(owner, spec)
        assert task is not None and task.task.state == task_state
        assert bundle.bundle.run.state == task_state
        assert invocation.phase == "RECEIVED" and invocation.receipt is not None
        result = invocation.receipt.response.exchange.result
        assert result.outcome == outcome
        assert (None if result.error is None else result.error.kind) == error_kind
        assert result.effects == effects
        if scenario == "UNSAFE_ACTION":
            assert [item.intent.operation for item in spec.run.actions] == [
                "external.write",
                "fake.write",
            ]
            assert len(bundle.bundle.actions) == 2
            assert bundle.bundle.actions[0].intent.operation == "external.write"
            assert bundle.bundle.actions[0].outcome == "FAILED"
            assert bundle.bundle.actions[1].outcome == "PLANNED"
            assert result.error is not None and result.error.kind == "PROVIDER_FAILURE"
        _assert_restart_settled(owner, submission_id)
    finally:
        if owner.thread.is_alive():
            owner.signal.set()
            owner.thread.join(30.0)


def test_hold_spec_is_cancelled_while_waiting_with_a_genuine_closed_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt = build_runtime(tmp_path)
    submission_id, spec = _submit_scenario(rt, "HOLD")
    gate_entered = threading.Event()
    original = FakeProviderAdapter._wait_for_gate

    async def observe_gate(
        adapter: FakeProviderAdapter,
        request: Any,
        cancellation: asyncio.Event | None,
        deadline: float,
    ) -> None:
        gate_entered.set()
        await original(adapter, request, cancellation, deadline)

    monkeypatch.setattr(FakeProviderAdapter, "_wait_for_gate", observe_gate)
    owner = _start_owner(rt, monkeypatch)
    try:
        assert gate_entered.wait(10.0)
        _request_cancel(owner, submission_id, spec)
        _wait_until(lambda: len(observations(owner.resources)) == 1, seconds=10.0)
        _stop_owner(owner, "command.stop.hold.cancel")
        stored = observations(owner.resources)[0]
        assert stored.observation.runner_observation.status == "CLOSED"
        assert stored.observation.runner_observation.task_state == "CANCELLED"
        assert audit_observation(owner.resources, stored.receipt.observation_id).support == (
            "JOURNAL_CLOSURE"
        )
        task, bundle, invocation = _facts(owner, spec)
        assert task.task.state == "CANCELLED"
        assert task.closure.run_state == "CANCELLED"
        assert bundle.bundle.run.state == "CANCELLED"
        result = invocation.receipt.response.exchange.result
        assert invocation.phase == "RECEIVED"
        assert result.outcome == "CANCELLED"
        assert result.started_at is not None
        assert result.effects == "NONE"
        _assert_restart_settled(owner, submission_id)
    finally:
        if owner.thread.is_alive():
            owner.signal.set()
            owner.thread.join(30.0)


def test_hold_timer_finishes_before_a_late_user_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rt = build_runtime(tmp_path)
    submission_id, spec = _submit_scenario(rt, "HOLD")
    gate_entered = threading.Event()
    original = FakeProviderAdapter._wait_for_gate

    async def observe_gate(
        adapter: FakeProviderAdapter,
        request: Any,
        cancellation: asyncio.Event | None,
        deadline: float,
    ) -> None:
        gate_entered.set()
        await original(adapter, request, cancellation, deadline)

    monkeypatch.setattr(FakeProviderAdapter, "_wait_for_gate", observe_gate)
    owner = _start_owner(rt, monkeypatch)
    try:
        assert gate_entered.wait(10.0)
        _wait_until(
            lambda: len(observations(owner.resources)) == 1, seconds=FIXTURE_HOLD_SECONDS + 10
        )
        _stop_owner(owner, "command.stop.hold.late")
        stored = observations(owner.resources)[0]
        task_before, bundle_before, invocation_before = _facts(owner, spec)
        assert task_before.task.state == "COMPLETED"
        assert bundle_before.bundle.run.state == "COMPLETED"
        assert invocation_before.receipt.response.exchange.result.outcome == "SUCCEEDED"
        _request_cancel(owner, submission_id, spec)
        task_after, bundle_after, invocation_after = _facts(owner, spec)
        assert task_after.task.state == "COMPLETED"
        assert bundle_after.bundle.run.state == "COMPLETED"
        assert invocation_after.receipt == invocation_before.receipt
        assert stored.observation.runner_observation.task_state == "COMPLETED"
        _assert_restart_settled(owner, submission_id)
    finally:
        if owner.thread.is_alive():
            owner.signal.set()
            owner.thread.join(30.0)
