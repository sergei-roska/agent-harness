"""Runtime evidence for fixture Task cancellation (M1-05f), over real stores and the real lane."""

# ruff: noqa: F811

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_fixture_dispatch_lane import (
    BLOCK_SECONDS,
    LaneWorld,
    OwnerThread,
    Rt,
    _process_released,
    _release_owner_threads,  # noqa: F401 - autouse fixture releases owner threads
    _stop_if_generation_active,
    _wait_command_settled,
    _wait_until,
    audit_observation,
    build_runtime,
    command,
    count_fake,
    entry,
    head_state,
    lane_threads,
    make_world,  # noqa: F401 - fixture
    observations,
    register,
)

from agent_harness.control_plane.fixture_cancellations import FixtureCancellationService
from agent_harness.control_plane.fixture_preparation import FixturePreparationBusy
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_dispatch_lane import FixtureDispatchLaneSeam, _UserCancel
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources
from agent_harness.runtime.fixture_restart import assess_fixture_restart
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.interfaces import StorageCorruptionError, StorageUnavailable
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.tasks import TaskKey

RUNTIME = "runtime.prepare"


def request_cancellation(resources: FixtureRuntimeResources, rt: Rt, name: str) -> Any:
    submission_id = f"submission.{name}"
    service = FixtureCancellationService(
        resources.submissions, resources.cancellations, RUNTIME, fixture_test_only=True
    )
    return service.request_cancellation(
        submission_id, rt.submitted[submission_id].scope, "actor.cancel"
    )


def facts(resources: FixtureRuntimeResources, name: str) -> tuple[Any, Any, Any]:
    """Return the Task head, the Run bundle and the invocation record of one submission."""
    with resources.preparer.prepare(f"submission.{name}") as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        spec = prepared.spec
        task = task_resources.tasks.get_task(
            TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        )
        bundle = task_resources.runs.get_run_bundle(spec.scope)
        record = task_resources.invocations.get_invocation(spec.invocation_plan.key)
    return task, bundle, record


def on_fake_entry(monkeypatch: pytest.MonkeyPatch) -> threading.Event:
    entered = threading.Event()
    original = FakeProviderAdapter.execute

    async def announcing(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        entered.set()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(FakeProviderAdapter, "execute", announcing)
    return entered


def assert_genuine_cancelled_closure(
    resources: FixtureRuntimeResources, name: str, *, started: bool
) -> None:
    task, bundle, record = facts(resources, name)
    assert task.task.state == "CANCELLED"
    assert task.closure is not None and task.closure.run_state == "CANCELLED"
    assert bundle.bundle.run.state == "CANCELLED"
    assert record.phase == "RECEIVED" and record.receipt is not None
    result = record.receipt.response.exchange.result
    assert result.outcome == "CANCELLED"
    assert (result.started_at is not None) is started
    assert result.effects == "NONE"
    assert task.closure.invocation_fingerprint == record.receipt.fingerprint


# ---------------------------------------------------------------------------
# The in-process latch
# ---------------------------------------------------------------------------


def test_latch_before_registration_is_applied_at_registration() -> None:
    latch = _UserCancel()
    assert latch.latched is False
    latch.latch()
    assert latch.latched is True
    loop = asyncio.new_event_loop()
    try:
        event = asyncio.Event()
        latch.register(event, loop)
        assert event.is_set()
    finally:
        loop.close()


def test_latch_after_registration_is_delivered_through_the_loop_thread() -> None:
    latch = _UserCancel()
    loop = asyncio.new_event_loop()
    seen: list[bool] = []

    async def body() -> None:
        event = asyncio.Event()
        latch.register(event, asyncio.get_running_loop())
        ready.set()
        await asyncio.wait_for(event.wait(), 10)
        seen.append(event.is_set())

    ready = threading.Event()
    thread = threading.Thread(target=lambda: loop.run_until_complete(body()))
    thread.start()
    assert ready.wait(BLOCK_SECONDS)
    latch.latch()
    thread.join(BLOCK_SECONDS)
    loop.close()
    assert seen == [True]


def test_latch_tolerates_a_closed_or_deregistered_loop() -> None:
    latch = _UserCancel()
    loop = asyncio.new_event_loop()
    latch.register(asyncio.Event(), loop)
    loop.close()
    latch.latch()
    assert latch.latched is True
    other = _UserCancel()
    other.register(asyncio.Event(), asyncio.new_event_loop())
    other.deregister()
    other.latch()
    assert other.latched is True


# ---------------------------------------------------------------------------
# 1. Request before the intent: never minted, other submissions still dispatch
# ---------------------------------------------------------------------------


def test_request_before_intent_resolves_without_minting_and_others_still_dispatch(
    make_world: Callable[..., LaneWorld],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world("one", "two")
    request_cancellation(world.resources, world.rt, "one")
    calls = count_fake(monkeypatch)
    prepared: list[str] = []
    original_prepare = world.resources.preparer.prepare

    def tracking(submission_id: str, *args: Any, **keywords: Any) -> Any:
        prepared.append(submission_id)
        return original_prepare(submission_id, *args, **keywords)

    monkeypatch.setattr(world.resources.preparer, "prepare", tracking)
    lane = world.lane()

    world.cycle(lane)
    cancelled = entry(world, lane, "one")
    assert cancelled.state == "RESOLVED"
    assert cancelled.last is not None
    assert cancelled.last.detail == "CANCELLED_BEFORE_INTENT"
    assert cancelled.last.registered_intent is False
    assert world.intents() == ()
    assert prepared == []
    assert calls == []
    assert observations(world.resources) == []

    world.cycle(lane)
    assert entry(world, lane, "two").state == "RESOLVED"
    assert set(prepared) == {"submission.two"}
    assert [item.receipt.submission_id for item in world.intents()] == ["submission.two"]
    assert calls == ["execute"]
    assert lane.failure is None and not lane.admission.closed
    # Repeated scans never resurrect the cancelled submission.
    world.cycle(lane)
    world.cycle(lane)
    assert [item.receipt.submission_id for item in world.intents()] == ["submission.two"]


def test_unavailable_cancellation_store_before_minting_is_uncounted_and_mints_nothing(
    make_world: Callable[..., LaneWorld],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world("one")
    calls = count_fake(monkeypatch)
    lane = world.lane()
    blocker = sqlite3.connect(
        world.rt.root / "cancellations.sqlite", timeout=0, isolation_level=None
    )
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        world.cycle(lane)
        assert entry(world, lane, "one").state == "ACTIVE"
        assert entry(world, lane, "one").counted == 0
        assert entry(world, lane, "one").last is not None
        assert entry(world, lane, "one").last.kind == "UNCOUNTED"
        assert entry(world, lane, "one").last.detail == "CANCELLATION_UNAVAILABLE"
        assert world.intents() == ()
        assert calls == []
        assert lane.failure is None and not lane.admission.closed
    finally:
        blocker.rollback()
        blocker.close()
    world.cycle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"
    assert len(world.intents()) == 1


def test_installed_owner_never_dispatches_a_submission_cancelled_while_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    rt.submit("two")
    calls = count_fake(monkeypatch)
    owner = OwnerThread(rt, monkeypatch)
    # The Runtime is not started: the request is durable before any owner exists.
    request_cancellation(owner.resources, rt, "one")
    assert owner.resources.intents.list_intents().summaries == ()
    owner.start()
    lane = owner.wait_running()
    _wait_until(lambda: len(observations(owner.resources)) == 1)
    owner.stop_command("command.stop1")
    assert owner.finish() == 0

    assert {
        item.receipt.submission_id for item in owner.resources.intents.list_intents().summaries
    } == {"submission.two"}
    assert [
        item.observation.original.receipt.submission_id for item in observations(owner.resources)
    ] == ["submission.two"]
    assert lane.ledger["submission.one"].state == "RESOLVED"
    assert lane.ledger["submission.one"].last is not None
    assert lane.ledger["submission.one"].last.detail == "CANCELLED_BEFORE_INTENT"
    assert lane.ledger["submission.two"].state == "RESOLVED"
    assert calls == ["execute"]
    assert head_state(owner) == "STOPPED"


# ---------------------------------------------------------------------------
# 2. Request during an admitted visit held at the fake's gate
# ---------------------------------------------------------------------------


def test_request_during_a_gated_visit_gives_a_genuine_cancelled_closure_and_a_passing_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    entered = on_fake_entry(monkeypatch)
    owner = OwnerThread(
        rt, monkeypatch, seam=FixtureDispatchLaneSeam(execution_gate=asyncio.Event())
    )
    owner.start()
    lane = owner.wait_running()
    assert entered.wait(BLOCK_SECONDS)
    assert observations(owner.resources) == []

    registration = request_cancellation(owner.resources, rt, "one")
    assert registration.created is True
    _wait_until(lambda: len(observations(owner.resources)) == 1)
    _wait_until(lambda: lane.ledger.get("submission.one") is not None)

    stored = observations(owner.resources)[0]
    assert stored.observation.runner_observation.status == "CLOSED"
    assert stored.observation.runner_observation.task_state == "CANCELLED"
    audit = audit_observation(owner.resources, stored.observation.observation_id)
    assert audit.support == "JOURNAL_CLOSURE"
    assert audit.claimed_status == "CLOSED"
    assert_genuine_cancelled_closure(owner.resources, "one", started=True)
    assert lane.ledger["submission.one"].state == "RESOLVED"
    assert not lane.admission.closed and lane.failure is None
    assert head_state(owner) == "RUNNING"

    owner.stop_command("command.stop1")
    assert owner.finish() == 0
    assert head_state(owner) == "STOPPED"

    # The restart gate classifies the retained user-cancelled visit as settled.
    lease = LocalOwnerLock(rt.root).acquire()
    try:
        assessment = assess_fixture_restart(owner.resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert assessment.settled_submission_ids == ("submission.one",)
    assert_genuine_cancelled_closure(owner.resources, "one", started=True)


GATED_OWNER_SCRIPT = """
import asyncio
import sys
from pathlib import Path

from agent_harness.runtime.fixture_dispatch_lane import FixtureDispatchLaneSeam
from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources

root, runtime_id, command_id = sys.argv[1:4]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)
seam = FixtureDispatchLaneSeam(execution_gate=asyncio.Event())
candidate = _OwnerCandidate(resources, lambda: False, None, lane_test_seam=seam)
raise SystemExit(candidate.run(command_id))
"""


def invocation_phase(rt: Rt, resources: FixtureRuntimeResources, name: str) -> str | None:
    """Read the invocation phase of a submission without touching Task resources."""
    original = resources.intents.get_submission_intent(f"submission.{name}")
    if original is None:
        return None
    path = rt.root / original.intent.relative_task_root / "invocations.sqlite"
    if not path.exists():
        return None
    try:
        database = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.2)
        try:
            rows = database.execute("SELECT record_json FROM invocations").fetchall()
        finally:
            database.close()
    except sqlite3.Error:
        return None
    return None if len(rows) != 1 else str(json.loads(rows[0][0])["phase"])


def test_gated_child_owner_cancels_genuinely_then_the_next_installed_generation_starts(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    controller = rt.controller()
    resources = controller._resources
    control = SQLiteRuntimeControlStore(
        rt.root / "runtime-control.sqlite", RUNTIME, mode="FIXTURE_DISPATCH"
    )
    register(control, command("command.start1", "START", 0))
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", GATED_OWNER_SCRIPT, str(rt.root), RUNTIME, "command.start1"],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(lambda: head_running(control), seconds=60)
        # The visit is held at the fake's gate once the invocation is marked DISPATCHED.
        _wait_until(lambda: invocation_phase(rt, resources, "one") == "DISPATCHED", seconds=60)
        assert observations(resources) == []
        assert request_cancellation(resources, rt, "one").created is True
        _wait_until(lambda: len(observations(resources)) == 1, seconds=60)
        stored = observations(resources)[0]
        assert stored.observation.runner_observation.status == "CLOSED"
        assert stored.observation.runner_observation.task_state == "CANCELLED"
        # The child still holds the Task preparation lock until the visit unbinds.
        _wait_until(lambda: task_unlocked(resources, "one"), seconds=60)
        assert audit_observation(resources, stored.observation.observation_id).support == (
            "JOURNAL_CLOSURE"
        )
        assert_genuine_cancelled_closure(resources, "one", started=True)

        register(control, command("command.stop1", "STOP", 1))
        assert process.wait(60) == 0
        head = control.get_head()
        assert head.owner is not None and head.owner.state == "STOPPED"

        restarted = controller.start(command("command.start2", "START", 1, seconds=60.0))
        assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
        _wait_command_settled(resources, "command.start2")
        start2 = resources.control.get_command("command.start2")
        assert start2 is not None and start2.outcome == "SUCCEEDED"
        owner = controller.inspect().head.owner
        assert owner is not None and owner.identity.generation == 2
        assert len(observations(resources)) == 1
        stopped = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
        assert stopped.command.outcome == "SUCCEEDED"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(BLOCK_SECONDS)
        _stop_if_generation_active(controller, 2, "command.stop2.cleanup")


def task_unlocked(resources: FixtureRuntimeResources, name: str) -> bool:
    try:
        facts(resources, name)
    except FixturePreparationBusy:
        return False
    return True


def head_running(control: SQLiteRuntimeControlStore) -> bool:
    head = control.get_head()
    return head.owner is not None and head.owner.state == "RUNNING"


def test_polling_errors_during_a_visit_do_not_close_admission_or_fail_the_lane(
    make_world: Callable[..., LaneWorld],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world("one")
    entered = on_fake_entry(monkeypatch)
    lane = world.lane(FixtureDispatchLaneSeam(execution_gate=asyncio.Event()))
    world.clock.advance()
    lane.step()
    assert lane._worker is not None
    assert entered.wait(BLOCK_SECONDS)

    store = world.resources.cancellations
    real = store.get_request
    reads: list[str] = []
    failures: list[Exception] = [
        StorageUnavailable("busy"),
        StorageCorruptionError("corrupt"),
        RuntimeError("unexpected"),
    ]

    def broken(submission_id: str) -> Any:
        reads.append(submission_id)
        raise failures[(len(reads) - 1) % len(failures)]

    monkeypatch.setattr(store, "get_request", broken)
    for _ in range(3):
        world.clock.advance()
        lane.step()
        assert lane.failure is None
        assert not lane.admission.closed
        assert lane.worker_alive
    assert reads == ["submission.one"] * 3

    # Polling is bounded to the scan interval: a second step inside it does not read again.
    world.clock.advance()
    lane.step()
    lane.step()
    assert len(reads) == 4
    assert lane.failure is None and not lane.admission.closed and lane.worker_alive
    monkeypatch.setattr(store, "get_request", real)

    # The next successful poll after the errors still delivers the request.
    request_cancellation(world.resources, world.rt, "one")
    world.clock.advance()
    lane.step()
    world.settle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"
    assert lane.failure is None and not lane.admission.closed
    assert_genuine_cancelled_closure(world.resources, "one", started=True)


# ---------------------------------------------------------------------------
# 3. Request present before the visit starts: mark, then pre-start CANCELLED receipt
# ---------------------------------------------------------------------------


def test_request_known_at_visit_start_still_marks_dispatched_and_cancels_pre_start(
    make_world: Callable[..., LaneWorld],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world("one")
    world.register_original("submission.one")
    request_cancellation(world.resources, world.rt, "one")
    calls = count_fake(monkeypatch)
    marks: list[Any] = []
    original_mark = SQLiteProviderInvocationStore.mark_dispatched

    def marked(self: SQLiteProviderInvocationStore, key: Any) -> Any:
        marks.append(key)
        return original_mark(self, key)

    monkeypatch.setattr(SQLiteProviderInvocationStore, "mark_dispatched", marked)
    lane = world.lane()

    world.cycle(lane)

    assert entry(world, lane, "one").state == "RESOLVED"
    assert entry(world, lane, "one").last is not None
    assert entry(world, lane, "one").last.detail == "CLOSED/JOURNAL_CLOSURE"
    stored = observations(world.resources)
    assert [item.observation.runner_observation.status for item in stored] == ["CLOSED"]
    assert stored[0].observation.runner_observation.task_state == "CANCELLED"
    assert len(marks) == 1
    assert calls == ["execute"]
    assert_genuine_cancelled_closure(world.resources, "one", started=False)
    assert lane.failure is None and not lane.admission.closed


# ---------------------------------------------------------------------------
# 4. Request after the receipt: the Task still closes COMPLETED
# ---------------------------------------------------------------------------


def test_request_after_the_receipt_leaves_the_task_completed(
    make_world: Callable[..., LaneWorld],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = make_world("one")
    original = SQLiteProviderInvocationStore.record_response

    def after_receipt(self: SQLiteProviderInvocationStore, *args: Any, **keywords: Any) -> Any:
        result = original(self, *args, **keywords)
        request_cancellation(world.resources, world.rt, "one")
        return result

    monkeypatch.setattr(SQLiteProviderInvocationStore, "record_response", after_receipt)
    lane = world.lane()

    world.cycle(lane)

    assert entry(world, lane, "one").state == "RESOLVED"
    stored = observations(world.resources)
    assert [item.observation.runner_observation.task_state for item in stored] == ["COMPLETED"]
    task, bundle, record = facts(world.resources, "one")
    assert task.task.state == "COMPLETED"
    assert bundle.bundle.run.state == "COMPLETED"
    assert record.receipt.response.exchange.result.outcome == "SUCCEEDED"
    assert world.resources.cancellations.get_request("submission.one") is not None
    world.cycle(lane)
    assert len(observations(world.resources)) == 1


# ---------------------------------------------------------------------------
# 6/7. STOP is unchanged; installed-child end to end
# ---------------------------------------------------------------------------


def test_stop_alone_still_closes_admission_and_ignores_the_cancellation_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    entered = on_fake_entry(monkeypatch)
    owner = OwnerThread(
        rt, monkeypatch, seam=FixtureDispatchLaneSeam(execution_gate=asyncio.Event())
    )
    owner.start()
    lane = owner.wait_running()
    assert entered.wait(BLOCK_SECONDS)
    owner.stop_command("command.stop1")
    assert owner.finish() == 0
    assert owner.resources.cancellations.list_requests().summaries == ()
    stored = observations(owner.resources)
    assert [item.observation.runner_observation.task_state for item in stored] == ["CANCELLED"]
    assert lane.ledger["submission.one"].state == "RESOLVED"
    assert lane_threads() == []


def test_installed_child_never_dispatches_a_submission_cancelled_while_queued(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    rt.submit("two")
    controller = rt.controller()
    resources = controller._resources
    request_cancellation(resources, rt, "one")

    started = controller.start(command("command.start1", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    assert started.spawned_candidate is True
    try:
        _wait_until(lambda: len(observations(resources)) == 1, seconds=90)
        assert {
            item.receipt.submission_id for item in resources.intents.list_intents().summaries
        } == {"submission.two"}
        stopped = controller.stop(command("command.stop1", "STOP", 1, seconds=20.0))
        assert stopped.command.outcome == "SUCCEEDED"
        _wait_until(lambda: _process_released(controller))

        rt.submit("three")
        restarted = controller.start(command("command.start2", "START", 1, seconds=60.0))
        assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
        _wait_command_settled(resources, "command.start2")
        # "three" follows "one" in catalog order, so its observation proves the later
        # generation already repeated the cancellation check for "one".
        _wait_until(lambda: len(observations(resources)) == 2, seconds=90)
        assert {
            item.receipt.submission_id for item in resources.intents.list_intents().summaries
        } == {
            "submission.two",
            "submission.three",
        }
        assert resources.cancellations.get_request("submission.one") is not None
        stopped_again = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
        assert stopped_again.command.outcome == "SUCCEEDED"
    finally:
        _stop_if_generation_active(controller, 2, "command.stop2.cleanup")
        _stop_if_generation_active(controller, 1, "command.stop1.cleanup")
