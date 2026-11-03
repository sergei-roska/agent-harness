"""Integration seam of restart parking (R), durable cancellation (F1) and scenario policy (F2).

Real child owner processes over real stores. A durable cancellation request is a claim, never an
execution fact: a restart parks an original whose execution has no journal closure, leaves the
request untouched, never re-invokes the original, and runs new work in the next generation.
"""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from test_fixture_dispatch_lane import (
    RUNTIME,
    _wait_command_settled,
    _wait_until,
    build_runtime,
    command,
    observations,
    register,
)
from test_fixture_restart import (
    _STOP_BEFORE_MARK,
    _assess,
    _read_old_facts,
    _released,
    _restart_and_dispatch_new_work,
    _stop_generation_if_active,
)
from test_fixture_scenarios_runtime import _submit_scenario

from agent_harness.control_plane.fixture_cancellations import FixtureCancellationService
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources

_CANCEL_THEN_CRASH = """
import os
import signal
import sys
from pathlib import Path

from agent_harness.control_plane.fixture_cancellations import FixtureCancellationService
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore

root, runtime_id, command_id, window, submission_id = sys.argv[1:6]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)


def request_then_die(*args, **keywords):
    stored = resources.submissions.get_submission(submission_id)
    service = FixtureCancellationService(
        resources.submissions, resources.cancellations, runtime_id, fixture_test_only=True
    )
    service.request_cancellation(submission_id, stored.request.scope, "actor.cancel")
    os.kill(os.getpid(), signal.SIGKILL)


if window == "before_mark":
    SQLiteProviderInvocationStore.mark_dispatched = request_then_die
elif window == "in_adapter":
    FakeProviderAdapter.execute = request_then_die
else:
    raise SystemExit(3)
raise SystemExit(_OwnerCandidate(resources, lambda: False, None).run(command_id))
"""

# window -> invocation phase left behind by the crash
_WINDOWS = {"before_mark": "PLANNED", "in_adapter": "DISPATCHED"}


def _cancellation_service(resources: FixtureRuntimeResources) -> FixtureCancellationService:
    return FixtureCancellationService(
        resources.submissions, resources.cancellations, RUNTIME, fixture_test_only=True
    )


def _crash_after_cancellation_request(rt: Any, window: str, submission_id: str) -> None:
    resources = rt.controller()._resources
    register(resources.control, command("command.crash.start", "START", 0, seconds=60.0))
    process = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _CANCEL_THEN_CRASH,
            str(rt.root),
            RUNTIME,
            "command.crash.start",
            window,
            submission_id,
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        assert process.wait(60.0) == -signal.SIGKILL
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


@pytest.mark.parametrize("window", list(_WINDOWS))
def test_cancellation_requested_then_owner_crash_parks_the_original_and_the_next_generation_runs(
    tmp_path: Path, window: str
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("crashed", 1)
    controller = rt.controller()
    resources = controller._resources
    _crash_after_cancellation_request(rt, window, old_submission)

    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    request_before = resources.cancellations.get_request(old_submission)
    assert request_before is not None
    task, _run, invocation, _sizes = _read_old_facts(resources, old_submission)
    assert task is not None and task.task.state == "RUNNING" and task.closure is None
    assert invocation is not None and invocation.phase == _WINDOWS[window]
    assert observations(resources) == []

    # The request is not an execution fact: the original is parked, never CONFLICT.
    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    assert assessment.settled_submission_ids == ()
    assert resources.cancellations.get_request(old_submission) == request_before

    # Generation 2 runs new work; the helper proves the old original is untouched
    # (not re-invoked, no observation, no closure) and the new Task closes in generation 2.
    _restart_and_dispatch_new_work(rt, controller, resources, old_submission, old_observations=0)

    assert resources.cancellations.get_request(old_submission) == request_before
    task_after, _run_after, invocation_after, _sizes_after = _read_old_facts(
        resources, old_submission
    )
    assert task_after == task
    assert invocation_after == invocation
    assert _cancellation_service(resources).get_request(old_submission) == request_before


def test_stop_leaving_cancelled_before_dispatch_with_a_user_request_then_start_runs_new_work(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("cancelled", 1)
    controller = rt.controller()
    resources = controller._resources
    register(resources.control, command("command.stop.start", "START", 0, seconds=60.0))
    child = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-c",
            _STOP_BEFORE_MARK,
            str(rt.root),
            RUNTIME,
            "command.stop.start",
        ],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(lambda: len(resources.intents.list_intents().summaries) == 1, seconds=60)
        scope = rt.submitted[old_submission].scope
        registered = _cancellation_service(resources).request_cancellation(
            old_submission, scope, "actor.cancel"
        )
        assert registered.created is True
        register(resources.control, command("command.stop1", "STOP", 1, seconds=60.0))
        assert child.wait(60.0) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()

    stored = resources.observations.list_observations().summaries
    assert [item.runner_observation.status for item in stored] == ["CANCELLED_BEFORE_DISPATCH"]
    task, _run, invocation, _sizes = _read_old_facts(resources, old_submission)
    assert task is not None and task.task.state == "RUNNING"
    assert invocation is not None and invocation.phase == "PLANNED"
    request_before = resources.cancellations.get_request(old_submission)
    assert request_before is not None

    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    assert resources.cancellations.get_request(old_submission) == request_before
    _restart_and_dispatch_new_work(rt, controller, resources, old_submission, old_observations=1)
    assert resources.cancellations.get_request(old_submission) == request_before


def _scenario_facts(resources: FixtureRuntimeResources, submission_id: str) -> tuple[Any, Any]:
    from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
    from agent_harness.state.tasks import TaskKey

    with resources.preparer.prepare(submission_id) as prepared:
        spec = prepared.spec
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        task = task_resources.tasks.get_task(
            TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        )
        bundle = task_resources.runs.get_run_bundle(spec.scope)
        invocation = task_resources.invocations.get_invocation(spec.invocation_plan.key)
    return task, (bundle, invocation)


@pytest.mark.parametrize(
    ("scenario", "outcome", "error_kind", "effects"),
    [
        ("UNSAFE_ACTION", "FAILED", "PROVIDER_FAILURE", "NONE"),
        ("PROVIDER_AUTH_ERROR", "FAILED", "AUTHENTICATION", "NONE"),
    ],
)
def test_scenario_and_action_policy_hold_in_generation_two_after_a_restart(
    tmp_path: Path, scenario: str, outcome: str, error_kind: str, effects: str
) -> None:
    rt = build_runtime(tmp_path)
    old_submission = rt.submit("crashed", 1)
    controller = rt.controller()
    resources = controller._resources
    _crash_after_cancellation_request(rt, "before_mark", old_submission)
    request_before = resources.cancellations.get_request(old_submission)
    assert request_before is not None
    old_facts = _read_old_facts(resources, old_submission)

    scenario_submission, spec = _submit_scenario(rt, scenario)
    try:
        restarted = controller.start(command("command.start2", "START", 1, seconds=120.0))
        assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
        _wait_command_settled(resources, "command.start2")
        durable = resources.control.get_command("command.start2")
        assert durable is not None and durable.outcome == "SUCCEEDED"
        head = resources.control.get_head()
        assert head.owner is not None and head.owner.identity.generation == 2
        _wait_until(lambda: len(observations(resources)) == 1, seconds=90)
        stopped = controller.stop(command("command.stop2", "STOP", 2, seconds=60.0))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        _stop_generation_if_active(controller, 2, "command.stop2.cleanup")
    _wait_until(lambda: _released(controller), seconds=20.0)

    stored = observations(resources)[0]
    assert stored.observation.observer_identity.generation == 2
    assert stored.observation.original.receipt.submission_id == scenario_submission
    assert stored.observation.runner_observation.status == "CLOSED"
    assert stored.observation.runner_observation.task_state == "FAILED"
    task, (bundle, invocation) = _scenario_facts(resources, scenario_submission)
    assert task.task.state == "FAILED" and task.closure is not None
    assert invocation.receipt is not None
    result = invocation.receipt.response.exchange.result
    assert result.outcome == outcome
    assert result.error is not None and result.error.kind == error_kind
    assert result.effects == effects
    if scenario == "UNSAFE_ACTION":
        assert bundle.bundle.actions[0].intent.operation == "external.write"
        assert bundle.bundle.actions[0].outcome == "FAILED"
        assert bundle.bundle.actions[1].outcome == "PLANNED"
    # The parked original and its cancellation request are untouched.
    assert _read_old_facts(resources, old_submission) == old_facts
    assert resources.cancellations.get_request(old_submission) == request_before
    assessment = _assess(rt, resources)
    assert assessment.unresolved_submission_ids == (old_submission,)
    assert assessment.settled_submission_ids == (scenario_submission,)
