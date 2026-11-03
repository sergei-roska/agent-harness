from __future__ import annotations

import asyncio
import dataclasses
import fcntl
import os
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import pytest
from test_fixture_dispatch_binding import _control
from test_fixture_preparation import _spec, _spec_with_task_id, _submit
from test_fixture_runtime_resources import _provision

import agent_harness.runtime.fixture_dispatch_lane as lane_module
import agent_harness.runtime.fixture_visit as fixture_visit
from agent_harness.contracts.runtime import RuntimeCommand, RuntimeOwnerIdentity
from agent_harness.control_plane.fixture_observation_audit import (
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixturePreparationConflict,
)
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_dispatch_lane import (
    FixtureDispatchLane,
    FixtureDispatchLaneSeam,
    intent_id_for,
    observation_id_for,
)
from agent_harness.runtime.fixture_owner import (
    FixtureOwnerController,
    FixtureOwnerError,
    _OwnerCandidate,
)
from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResources,
    open_fixture_runtime_resources,
)
from agent_harness.runtime.fixture_restart import assess_fixture_restart
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.fixture_visit import (
    FixtureDispatchAdmission,
    FixtureDispatchVisitConflict,
)
from agent_harness.runtime.local import LocalOwnerLock, observe_process
from agent_harness.state.dispatch import FixtureDispatchIntent
from agent_harness.state.dispatch_observations import DispatchObservationStoreFull
from agent_harness.state.interfaces import StorageCorruptionError, StorageUnavailable
from agent_harness.state.runtime_control import (
    RegisterCommand,
    RequireRecovery,
    RuntimeControlStoreConflict,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.tasks import TaskKey

RUNTIME = "runtime.prepare"
RUNNER_LOCK = ".agent-harness-fixture-task.lock"
LANE_PREFIX = "fixture-dispatch-lane"
BLOCK_SECONDS = 30.0


def _wait_until(predicate: Callable[[], bool], *, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition was not reached before timeout")


def _wait_command_settled(resources: FixtureRuntimeResources, command_id: str) -> None:
    """Wait for the durable command outcome; the controller's own wait is bounded (5 s)."""
    _wait_until(
        lambda: (
            (current := resources.control.get_command(command_id)) is not None
            and current.outcome != "PENDING"
        ),
        seconds=90,
    )


def lane_threads() -> list[str]:
    return [item.name for item in threading.enumerate() if item.name.startswith(LANE_PREFIX)]


class Blocker:
    """Explicit-event gate: the chosen call blocks until released; other calls pass."""

    def __init__(self, block_call: int = 1) -> None:
        self.block_call = block_call
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0
        self._lock = threading.Lock()

    def wrap(self, function: Callable[..., Any]) -> Callable[..., Any]:
        def blocked(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                self.calls += 1
                chosen = self.calls == self.block_call
            if chosen:
                self.entered.set()
                assert self.release.wait(BLOCK_SECONDS), "blocker was never released"
            return function(*args, **kwargs)

        return blocked


@dataclasses.dataclass
class Rt:
    """A real provisioned fixture Runtime root with a configuration source."""

    root: Path
    source: Any
    submitted: dict[str, Any] = dataclasses.field(default_factory=dict)

    def submit(self, name: str, revision: int = 1) -> str:
        spec = _spec_with_task_id(_spec(revision), f"task.{name}")
        for number in range(1, revision + 1):
            project = spec.project.model_copy(update={"config_revision": number})
            if self.source.get_project_revision(project.project_id, number) is None:
                self.source.save_project_revision(project, number - 1 if number > 1 else None)
        if self.source.get_snapshot(spec.project.project_id, spec.snapshot.snapshot_id) is None:
            self.source.save_snapshot(spec.snapshot)
        submission_id = f"submission.{name}"
        _submit(self.root, self.source, spec, submission_id)
        self.submitted[submission_id] = spec
        return submission_id

    def task_root(self, submission_id: str) -> Path:
        resources = open_fixture_runtime_resources(self.root, RUNTIME, fixture_test_only=True)
        with resources.preparer.prepare(submission_id) as prepared:
            return prepared.state_directory

    def controller(self) -> FixtureOwnerController:
        return FixtureOwnerController(self.root, RUNTIME, fixture_test_only=True)


def build_runtime(tmp_path: Path) -> Rt:
    root = tmp_path / "state"
    _provision(root, runtime_id=RUNTIME)
    from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore

    return Rt(root, SQLiteConfigurationStore(root / "configuration.sqlite"))


def command(
    command_id: str,
    operation: Literal["START", "STOP"],
    target_generation: int,
    *,
    seconds: float = 60.0,
) -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME,
        actor_ref="actor.lane",
        operation=operation,
        target_generation=target_generation,
        requested_at=now,
        deadline=now + timedelta(seconds=seconds),
    )


def register(store: SQLiteRuntimeControlStore, value: RuntimeCommand) -> None:
    for attempt in range(50):
        try:
            store.apply(
                RuntimeControlWriteRequest(
                    write_id=f"write.{value.command_id}.{attempt}",
                    runtime_id=RUNTIME,
                    expected_revision=store.get_head().revision,
                    operation=RegisterCommand(command=value),
                )
            )
            return
        except RuntimeControlStoreConflict:
            continue
    raise AssertionError("command registration kept conflicting")


OWNERS: list[OwnerThread] = []


@pytest.fixture(autouse=True)
def _release_owner_threads() -> Iterator[None]:
    yield
    owners = list(OWNERS)
    OWNERS.clear()
    for owner in owners:
        owner.signal.set()
    for owner in owners:
        if owner.thread.is_alive():
            owner.thread.join(BLOCK_SECONDS)


class OwnerThread:
    """The real owner candidate run in a thread of this process, with explicit hooks."""

    def __init__(
        self,
        rt: Rt,
        monkeypatch: pytest.MonkeyPatch,
        *,
        seam: FixtureDispatchLaneSeam | None = None,
        start_id: str = "command.start1",
        on_hook: Callable[[str, str], None] | None = None,
    ) -> None:
        self.rt = rt
        self.on_hook = on_hook
        self.resources = open_fixture_runtime_resources(rt.root, RUNTIME, fixture_test_only=True)
        self.signal = threading.Event()
        self.log: list[tuple[str, str, bool, bool, list[str]]] = []
        self.start_id = start_id
        self.candidate = _OwnerCandidate(
            self.resources, self.signal.is_set, self._hook, lane_test_seam=seam
        )
        self.status: int | None = None
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, name="owner-under-test", daemon=True)
        OWNERS.append(self)
        self.control = SQLiteRuntimeControlStore(
            rt.root / "runtime-control.sqlite", RUNTIME, mode="FIXTURE_DISPATCH"
        )
        original_close = LocalOwnerLock.close
        owner = self

        def close(lease: LocalOwnerLock) -> None:
            if threading.current_thread() is owner.thread and lease._state_root == rt.root:
                owner.log.append(("lease_close", "", True, False, lane_threads()))
            original_close(lease)

        monkeypatch.setattr(LocalOwnerLock, "close", close)

    def _hook(self, operation: Any, phase: str, receipt: Any) -> None:
        lane = self.candidate.lane
        closed = lane is not None and lane.admission.closed
        alive = lane is not None and lane.worker_alive
        self.log.append((operation.operation, phase, closed, alive, lane_threads()))
        if self.on_hook is not None:
            self.on_hook(operation.operation, phase)

    def _run(self) -> None:
        try:
            self.status = self.candidate.run(self.start_id)
        except BaseException as error:
            self.error = error

    def start(self) -> None:
        register(self.control, command(self.start_id, "START", 0))
        self.thread.start()

    def head(self) -> Any:
        return self.control.get_head()

    def wait_running(self) -> FixtureDispatchLane:
        # The lane is installed only after the READY acknowledgement and never removed, so this
        # cannot be missed. Polling for the transient RUNNING head state can be: a lane that
        # fails at once moves the owner on to RECOVERY_REQUIRED before the next poll.
        _wait_until(lambda: self.candidate.lane is not None)
        lane = self.candidate.lane
        assert lane is not None
        return lane

    def finish(self) -> int:
        self.thread.join(BLOCK_SECONDS)
        assert not self.thread.is_alive()
        assert self.error is None, repr(self.error)
        assert self.status is not None
        assert lane_threads() == []
        return self.status

    def ops(self) -> list[tuple[str, str]]:
        return [(item[0], item[1]) for item in self.log]

    def stop_command(self, name: str, *, seconds: float = 60.0) -> RuntimeCommand:
        value = command(name, "STOP", 1, seconds=seconds)
        register(self.control, value)
        return value


def spy(calls: list[str], label: str, function: Callable[..., Any]) -> Callable[..., Any]:
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        calls.append(label)
        return function(*args, **kwargs)

    return wrapped


def count_fake(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    original = FakeProviderAdapter.execute

    async def counting(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        calls.append("execute")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(FakeProviderAdapter, "execute", counting)
    return calls


def observations(resources: FixtureRuntimeResources) -> list[Any]:
    return [
        resources.observations.get_observation(item.receipt.observation_id)
        for item in resources.observations.list_observations().summaries
    ]


def audit_observation(resources: FixtureRuntimeResources, observation_id: str) -> Any:
    stored = resources.observations.get_observation(observation_id)
    assert stored is not None
    with resources.binder.bind(stored.observation.original.intent, fixture_test_only=True) as bound:
        task_resources = open_existing_fixture_task_resources(
            bound.preparation, fixture_test_only=True
        )
        return audit_fixture_dispatch_observation(
            bound,
            observation_id,
            observations=resources.observations,
            control=resources.control,
            tasks=task_resources.tasks,
            runs=task_resources.runs,
            invocations=task_resources.invocations,
            fixture_test_only=True,
        )


# ---------------------------------------------------------------------------
# Lane worlds: a RUNNING generation with a held lease and no owner thread.
# ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float = 2.0) -> None:
        self.now += seconds


@dataclasses.dataclass
class LaneWorld:
    rt: Rt
    resources: FixtureRuntimeResources
    lease: LocalOwnerLock
    owner: RuntimeOwnerIdentity
    clock: Clock
    control_lock: threading.Lock
    lanes: list[FixtureDispatchLane]

    def lane(self, seam: FixtureDispatchLaneSeam | None = None) -> FixtureDispatchLane:
        lane = FixtureDispatchLane(
            self.resources,
            self.lease,
            self.owner,
            "command.start",
            self.control_lock,
            seam=seam,
            clock=self.clock,
        )
        self.lanes.append(lane)
        return lane

    def settle(self, lane: FixtureDispatchLane) -> None:
        """Wait for the current worker and let the lane collect it without a new scan."""
        worker = lane._worker
        if worker is not None:
            worker.join(BLOCK_SECONDS)
            assert not worker.is_alive()
        lane.step()

    def cycle(self, lane: FixtureDispatchLane) -> None:
        """Advance past the scan interval, start at most one worker and collect it."""
        self.clock.advance()
        lane.step()
        self.settle(lane)

    def intents(self) -> Any:
        return self.resources.intents.list_intents().summaries

    def register_original(
        self, submission_id: str, owner: RuntimeOwnerIdentity | None = None
    ) -> Any:
        identity = self.owner if owner is None else owner
        with self.resources.preparer.prepare(submission_id) as prepared:
            result = prepared.result
        intent = FixtureDispatchIntent(
            test_only=True,
            intent_id=intent_id_for(RUNTIME, identity.generation, submission_id),
            submission_receipt=result.receipt,
            owner_identity=identity,
            control_revision=3,
            start_command_id="command.start",
            requested_at=datetime.now(UTC),
            spec_sha256=result.spec_sha256,
            history_sha256=result.history_sha256,
            prepared_project_revision=result.prepared_project_revision,
            snapshot_id=result.snapshot_id,
            relative_task_root=result.relative_task_root,
        )
        return self.resources.intents.register(intent)


@pytest.fixture
def make_world(tmp_path: Path) -> Iterator[Callable[..., LaneWorld]]:
    worlds: list[LaneWorld] = []

    def build(*names: str) -> LaneWorld:
        rt = build_runtime(tmp_path)
        for name in names or ("one",):
            rt.submit(name)
        _, owner, _ = _control(rt.root / "runtime-control.sqlite")
        lease = LocalOwnerLock(rt.root).acquire()
        resources = open_fixture_runtime_resources(rt.root, RUNTIME, fixture_test_only=True)
        world = LaneWorld(rt, resources, lease, owner, Clock(), threading.Lock(), [])
        worlds.append(world)
        return world

    yield build
    for world in worlds:
        for lane in world.lanes:
            lane.drain()
        world.lease.close()
    assert lane_threads() == []


def entry(world: LaneWorld, lane: FixtureDispatchLane, name: str) -> Any:
    return lane.ledger[f"submission.{name}"]


def test_discovery_mints_visits_and_resolves_in_catalog_order_one_at_a_time(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one", "two", "three")
    order: list[str] = []
    state = {"active": 0, "max": 0}
    original = fixture_visit.visit_bound_fixture_dispatch

    async def tracked(bound: Any, observation_id: str, **keywords: Any) -> Any:
        state["active"] += 1
        state["max"] = max(state["max"], state["active"])
        order.append(bound.original.intent.submission_receipt.submission_id)
        try:
            return await original(bound, observation_id, **keywords)
        finally:
            state["active"] -= 1

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", tracked)
    lane = world.lane()
    for _ in range(3):
        world.cycle(lane)

    assert order == ["submission.one", "submission.two", "submission.three"]
    assert state["max"] == 1
    assert {name: entry(world, lane, name).state for name in ("one", "two", "three")} == {
        "one": "RESOLVED",
        "two": "RESOLVED",
        "three": "RESOLVED",
    }
    stored = observations(world.resources)
    assert [item.observation.runner_observation.status for item in stored] == ["CLOSED"] * 3
    for item in stored:
        audit = audit_observation(world.resources, item.observation.observation_id)
        assert audit.support == "JOURNAL_CLOSURE"
    generation = world.owner.generation
    for item in world.intents():
        assert item.receipt.intent_id == intent_id_for(
            RUNTIME, generation, item.receipt.submission_id
        )

    # A submission registered later is discovered by a later scan.
    world.rt.submit("four")
    world.cycle(lane)
    assert entry(world, lane, "four").state == "RESOLVED"
    assert order[-1] == "submission.four"
    assert lane.failure is None


def test_discovery_pages_through_the_catalog_and_resolved_entries_are_skipped(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one", "two", "three")
    monkeypatch.setattr(lane_module, "_PAGE_SIZE", 1)
    seen: list[str] = []
    original = fixture_visit.visit_bound_fixture_dispatch

    async def tracked(bound: Any, observation_id: str, **keywords: Any) -> Any:
        seen.append(bound.original.intent.submission_receipt.submission_id)
        return await original(bound, observation_id, **keywords)

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", tracked)
    lane = world.lane()
    for _ in range(3):
        world.cycle(lane)

    assert seen == ["submission.one", "submission.two", "submission.three"]
    world.cycle(lane)
    assert lane._worker is None
    assert len(seen) == 3


def test_scan_interval_and_busy_worker_gate_the_step(
    make_world: Callable[..., LaneWorld],
) -> None:
    world = make_world("one", "two")
    lane = world.lane()
    lane.step()
    first = lane._worker
    assert first is not None
    world.settle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"

    # Less than one second since the previous scan: no new scan, no worker.
    world.clock.advance(0.5)
    lane.step()
    assert lane._worker is None
    assert "submission.two" not in lane.ledger

    world.clock.advance(0.6)
    lane.step()
    assert lane._worker is not None
    world.settle(lane)
    assert entry(world, lane, "two").state == "RESOLVED"


def test_discovery_under_held_external_locks_changes_nothing_then_proceeds(
    make_world: Callable[..., LaneWorld],
) -> None:
    world = make_world("one")
    lane = world.lane()
    for name in ("submissions.sqlite", "dispatch-intents.sqlite"):
        blocker = sqlite3.connect(world.rt.root / name, timeout=0, isolation_level=None)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            world.clock.advance()
            lane.step()
            assert lane._worker is None
            assert lane.ledger == {}
            assert lane.failure is None
            assert not lane.admission.closed
        finally:
            blocker.rollback()
            blocker.close()
    world.cycle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"


def test_foreign_original_is_parked_not_visited(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one", "two")
    foreign = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=7, owner_token="a" * 64)
    world.register_original("submission.one", owner=foreign)
    calls = count_fake(monkeypatch)
    visited: list[str] = []
    original = fixture_visit.visit_bound_fixture_dispatch

    async def tracked(bound: Any, observation_id: str, **keywords: Any) -> Any:
        visited.append(bound.original.intent.submission_receipt.submission_id)
        return await original(bound, observation_id, **keywords)

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", tracked)
    lane = world.lane()
    world.cycle(lane)

    assert entry(world, lane, "one").state == "PARKED"
    assert entry(world, lane, "one").foreign is True
    assert visited == ["submission.two"]
    assert len(calls) == 1
    summaries = world.intents()
    assert {item.receipt.submission_id for item in summaries} == {
        "submission.one",
        "submission.two",
    }
    world.cycle(lane)
    assert visited == ["submission.two"]
    assert observations(world.resources)[
        0
    ].observation.original.intent.submission_receipt.submission_id == ("submission.two")


def test_unexpected_lane_error_is_recorded_closes_admission_and_never_raises(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()

    def broken(now: float) -> Any:
        raise RuntimeError("scan failed")

    monkeypatch.setattr(lane, "_scan", broken)
    world.clock.advance()
    lane.step()

    assert lane.failure == "RuntimeError"
    assert lane.admission.closed
    lane.step()
    assert lane._worker is None


def test_corrupt_discovery_read_is_a_lane_failure_not_a_quiet_retry(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()

    def corrupt(**keywords: Any) -> Any:
        raise StorageCorruptionError("catalog is corrupt")

    monkeypatch.setattr(world.resources.submissions, "list_submissions", corrupt)
    world.clock.advance()
    lane.step()

    assert lane.failure == "StorageCorruptionError"
    assert lane.admission.closed


def test_worker_that_leaves_no_result_is_a_recorded_failure(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()
    # A worker ending on a BaseException leaves exactly this state: a joined thread, no outcome.
    monkeypatch.setattr(lane, "_work", lambda job: None)
    world.clock.advance()
    lane.step()
    worker = lane._worker
    assert worker is not None
    worker.join(BLOCK_SECONDS)
    lane.step()

    assert lane.failure == "WorkerLeftNoResult"
    assert lane.admission.closed
    assert lane_threads() == []


def test_uncounted_outcomes_never_park(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()
    mode = {"value": "not_admitted"}

    original_history = FixtureDispatchAdmission.start_history_admits

    def history(self: FixtureDispatchAdmission, head: Any, start_command_id: str) -> bool:
        if mode["value"] == "not_admitted":
            return False
        return original_history(self, head, start_command_id)

    monkeypatch.setattr(FixtureDispatchAdmission, "start_history_admits", history)
    original_prepare = world.resources.preparer.prepare

    def prepare(submission_id: str) -> Any:
        if mode["value"] == "busy":
            raise FixturePreparationBusy("rival holds the lock")
        if mode["value"] == "unavailable":
            raise StorageUnavailable("catalog is busy")
        return original_prepare(submission_id)

    monkeypatch.setattr(world.resources.preparer, "prepare", prepare)
    for value in ("not_admitted", "busy", "unavailable"):
        mode["value"] = value
        for _ in range(7):
            world.cycle(lane)
            assert entry(world, lane, "one").state == "ACTIVE"
        assert entry(world, lane, "one").counted == 0
        assert entry(world, lane, "one").last is not None
    assert world.intents() == ()
    assert not world.rt.root.joinpath("fixture-tasks-v1").exists() or not any(
        world.rt.root.joinpath("fixture-tasks-v1").iterdir()
    )

    mode["value"] = "pass"
    world.cycle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"
    assert entry(world, lane, "one").counted == 0


def test_retry_is_not_due_before_one_second(make_world: Callable[..., LaneWorld]) -> None:
    world = make_world("one")
    lane = world.lane()
    calls: list[int] = []
    original = world.resources.preparer.prepare

    def prepare(submission_id: str) -> Any:
        calls.append(1)
        raise FixturePreparationBusy("busy")

    world.resources.preparer.prepare = prepare  # type: ignore[method-assign]
    try:
        world.clock.advance()
        lane.step()
        world.settle(lane)
        assert len(calls) == 1
        # Scan interval elapsed would require 1 s; the retry is due 1 s after the outcome.
        world.clock.advance(0.9)
        lane.step()
        assert len(calls) == 1
        world.clock.advance(0.2)
        lane.step()
        world.settle(lane)
        assert len(calls) == 2
    finally:
        world.resources.preparer.prepare = original  # type: ignore[method-assign]


def test_counted_busy_observation_parks_on_the_fifth_and_advances_observation_ids(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    task_root = world.rt.task_root("submission.one")
    original = fixture_visit.visit_bound_fixture_dispatch

    async def with_rival_runner(bound: Any, observation_id: str, **keywords: Any) -> Any:
        descriptor = os.open(task_root / RUNNER_LOCK, os.O_RDWR)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return await original(bound, observation_id, **keywords)
        finally:
            os.close(descriptor)

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", with_rival_runner)
    lane = world.lane()
    for number in range(1, 5):
        world.cycle(lane)
        assert entry(world, lane, "one").counted == number
        assert entry(world, lane, "one").state == "ACTIVE"
    world.cycle(lane)
    assert entry(world, lane, "one").counted == 5
    assert entry(world, lane, "one").state == "PARKED"

    stored = observations(world.resources)
    assert [item.observation.runner_observation.status for item in stored] == ["BUSY"] * 5
    intent_id = stored[0].observation.original.intent.intent_id
    assert sorted(item.observation.observation_id for item in stored) == sorted(
        observation_id_for(world.owner.generation, intent_id, number) for number in range(5)
    )
    world.cycle(lane)
    assert len(observations(world.resources)) == 5


def test_rival_runner_lock_yields_uncounted_preparation_busy_that_never_parks(
    make_world: Callable[..., LaneWorld],
) -> None:
    world = make_world("one")
    world.register_original("submission.one")
    task_root = world.rt.task_root("submission.one")
    lane = world.lane()
    descriptor = os.open(task_root / RUNNER_LOCK, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for _ in range(9):
            world.cycle(lane)
            assert entry(world, lane, "one").state == "ACTIVE"
            assert entry(world, lane, "one").counted == 0
        assert observations(world.resources) == []
    finally:
        os.close(descriptor)
    world.cycle(lane)
    assert entry(world, lane, "one").state == "RESOLVED"
    assert entry(world, lane, "one").last is not None


def test_preparation_failure_parks_on_the_fifth_counted_outcome(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()

    def prepare(submission_id: str) -> Any:
        raise FixturePreparationConflict("retained facts conflict")

    monkeypatch.setattr(world.resources.preparer, "prepare", prepare)
    for number in range(1, 5):
        world.cycle(lane)
        assert entry(world, lane, "one").counted == number
        assert entry(world, lane, "one").state == "ACTIVE"
    world.cycle(lane)
    assert entry(world, lane, "one").state == "PARKED"
    assert world.intents() == ()


@pytest.mark.parametrize("mode", ["conflict", "after_observation"])
def test_visit_conflict_and_error_after_observation_are_counted(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    world = make_world("one")
    original = fixture_visit.visit_bound_fixture_dispatch

    async def flaky(bound: Any, observation_id: str, **keywords: Any) -> Any:
        if mode == "conflict":
            raise FixtureDispatchVisitConflict("observation_id is already used")
        await original(bound, observation_id, **keywords)
        raise RuntimeError("failure after the observation was registered")

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", flaky)
    lane = world.lane()
    world.cycle(lane)

    assert entry(world, lane, "one").counted == 1
    last = entry(world, lane, "one").last
    assert last is not None
    assert last.registered_intent
    assert last.registered_observation is (mode == "after_observation")
    assert len(observations(world.resources)) == (1 if mode == "after_observation" else 0)


@pytest.mark.parametrize("store", ["observations", "intents"])
def test_store_full_parks_immediately(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch, store: str
) -> None:
    from agent_harness.state.dispatch import DispatchIntentStoreFull

    world = make_world("one")
    lane = world.lane()
    error = DispatchObservationStoreFull if store == "observations" else DispatchIntentStoreFull

    def full(*args: Any, **kwargs: Any) -> Any:
        raise error("full")

    monkeypatch.setattr(getattr(world.resources, store), "register", full)
    world.cycle(lane)
    assert entry(world, lane, "one").state == "PARKED"
    assert entry(world, lane, "one").counted == 0


def test_waiting_reconciliation_parks_without_a_second_adapter_call(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    calls = count_fake(monkeypatch)
    lane = world.lane(FixtureDispatchLaneSeam(scenario="UNKNOWN_OUTCOME"))
    world.cycle(lane)

    assert entry(world, lane, "one").state == "PARKED"
    stored = observations(world.resources)
    assert [item.observation.runner_observation.status for item in stored] == [
        "WAITING_RECONCILIATION"
    ]
    for _ in range(4):
        world.cycle(lane)
    assert len(calls) == 1
    assert len(observations(world.resources)) == 1
    # A PARKED original is retained and unresolved; it is parked, not a START blocker.
    assert len(world.intents()) == 1


def test_existing_observation_id_advances_the_attempt_before_the_visit(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    world.register_original("submission.one")
    intent_id = intent_id_for(RUNTIME, world.owner.generation, "submission.one")
    taken = {observation_id_for(world.owner.generation, intent_id, n) for n in (0, 1)}
    original = world.resources.observations.get_observation

    def get(observation_id: str) -> Any:
        if observation_id in taken:
            return object()
        return original(observation_id)

    monkeypatch.setattr(world.resources.observations, "get_observation", get)
    used: list[str] = []
    visit = fixture_visit.visit_bound_fixture_dispatch

    async def tracked(bound: Any, observation_id: str, **keywords: Any) -> Any:
        used.append(observation_id)
        return await visit(bound, observation_id, **keywords)

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", tracked)
    lane = world.lane()
    world.cycle(lane)

    assert used == [observation_id_for(world.owner.generation, intent_id, 2)]
    assert entry(world, lane, "one").state == "RESOLVED"


def test_observation_id_range_exhaustion_is_a_counted_error(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    world.register_original("submission.one")
    monkeypatch.setattr(world.resources.observations, "get_observation", lambda value: object())
    lane = world.lane()
    for number in range(1, 5):
        world.cycle(lane)
        assert entry(world, lane, "one").counted == number
    world.cycle(lane)
    assert entry(world, lane, "one").state == "PARKED"
    assert observations(world.resources) == []


def test_closed_between_pre_bind_check_and_mint_prepares_nothing(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    original = FixtureDispatchAdmission.start_history_admits

    def close_after(self: FixtureDispatchAdmission, head: Any, start_command_id: str) -> bool:
        value = original(self, head, start_command_id)
        self.close()
        return value

    monkeypatch.setattr(FixtureDispatchAdmission, "start_history_admits", close_after)
    prepared: list[str] = []
    bound: list[str] = []
    real_prepare = world.resources.preparer.prepare
    real_bind = world.resources.binder.bind
    monkeypatch.setattr(
        world.resources.preparer,
        "prepare",
        spy(prepared, "prepare", real_prepare),
    )
    monkeypatch.setattr(
        world.resources.binder,
        "bind",
        spy(bound, "bind", real_bind),
    )
    lane = world.lane()
    world.clock.advance()
    lane.step()
    world.settle(lane)

    assert prepared == [] and bound == []
    assert world.intents() == ()
    assert not world.rt.root.joinpath("fixture-tasks-v1").exists()
    assert entry(world, lane, "one").counted == 0
    # The latch stays closed: no later step starts a worker.
    world.clock.advance(5)
    lane.step()
    assert lane._worker is None


def test_closed_between_pre_bind_check_and_bind_binds_and_registers_nothing(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()
    real_ids = lane._observation_id

    def close_after_id(intent_id: str) -> str:
        value = real_ids(intent_id)
        lane.admission.close()
        return value

    monkeypatch.setattr(lane, "_observation_id", close_after_id)
    bound: list[str] = []
    real_bind = world.resources.binder.bind
    monkeypatch.setattr(
        world.resources.binder,
        "bind",
        spy(bound, "bind", real_bind),
    )
    world.clock.advance()
    lane.step()
    world.settle(lane)

    assert bound == []
    assert world.intents() == ()
    assert observations(world.resources) == []
    assert entry(world, lane, "one").counted == 0


def test_closed_before_a_revisit_binds_nothing(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    world.register_original("submission.one")
    lane = world.lane()
    original = FixtureDispatchAdmission.start_history_admits

    def close_after(self: FixtureDispatchAdmission, head: Any, start_command_id: str) -> bool:
        value = original(self, head, start_command_id)
        self.close()
        return value

    monkeypatch.setattr(FixtureDispatchAdmission, "start_history_admits", close_after)
    bound: list[str] = []
    real_bind = world.resources.binder.bind
    monkeypatch.setattr(
        world.resources.binder,
        "bind",
        spy(bound, "bind", real_bind),
    )
    world.clock.advance()
    lane.step()
    world.settle(lane)

    assert bound == []
    assert observations(world.resources) == []
    assert not world.rt.root.joinpath("fixture-tasks-v1").exists() or not any(
        path.name == "execution.sqlite"
        for path in world.rt.root.joinpath("fixture-tasks-v1").rglob("*")
    )


def test_worker_event_loop_waits_for_offloaded_work_that_outlasts_the_visit(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world("one")
    lane = world.lane()
    started = threading.Event()
    release = threading.Event()
    returned = threading.Event()

    def blocker() -> None:
        started.set()
        assert release.wait(BLOCK_SECONDS)

    async def stub(bound: Any, observation_id: str, **keywords: Any) -> str:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, blocker)
        await loop.run_in_executor(None, started.wait, BLOCK_SECONDS)
        return "visit-body-returned"

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", stub)
    results: list[Any] = []

    def run() -> None:
        results.append(lane._run_visit(object(), "obs-test"))  # type: ignore[arg-type]
        returned.set()

    thread = threading.Thread(target=run, name=f"{LANE_PREFIX}-probe")
    thread.start()
    assert started.wait(BLOCK_SECONDS)
    # The visit body has returned or is about to; the worker must still wait for the executor.
    assert not returned.wait(0.3)
    assert any(name.startswith(f"{LANE_PREFIX}-exec") for name in lane_threads())
    release.set()
    thread.join(BLOCK_SECONDS)
    assert returned.is_set()
    assert results == ["visit-body-returned"]
    assert lane_threads() == []


def test_lane_constructor_requires_a_real_lock(make_world: Callable[..., LaneWorld]) -> None:
    world = make_world("one")
    with pytest.raises(Exception):
        FixtureDispatchLane(
            world.resources,
            world.lease,
            world.owner,
            "command.start",
            object(),  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# control_lock: the owner's own control calls are serialized against admission checks.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("locked", [True, False])
def test_owner_control_writes_are_serialized_against_admission_checks(
    make_world: Callable[..., LaneWorld], monkeypatch: pytest.MonkeyPatch, locked: bool
) -> None:
    world = make_world("one")
    candidate = _OwnerCandidate(world.resources, lambda: False, None)
    admission = FixtureDispatchAdmission(
        world.resources,
        world.lease,
        world.owner,
        control_lock=candidate.control_lock if locked else None,
        fixture_test_only=True,
    )
    store = world.resources.control
    state = {"applying": False, "overlap": False}
    reader_entered = threading.Event()
    results: list[Any] = []
    readers: list[threading.Thread] = []
    real_apply = store.apply
    real_head = store.get_head

    def head() -> Any:
        if state["applying"]:
            state["overlap"] = True
        reader_entered.set()
        return real_head()

    def apply(request: Any) -> Any:
        state["applying"] = True
        try:
            reader = threading.Thread(target=lambda: results.append(admission.check()))
            readers.append(reader)
            reader.start()
            if locked:
                reader.join(0.2)
                assert reader.is_alive(), "the admission check ran while the owner wrote"
            else:
                assert reader_entered.wait(BLOCK_SECONDS)
            receipt = real_apply(request)
        finally:
            state["applying"] = False
        return receipt

    monkeypatch.setattr(store, "get_head", head)
    monkeypatch.setattr(store, "apply", apply)
    register_value = command("command.interleave", "STOP", 1)
    candidate.control.apply(
        RuntimeControlWriteRequest(
            write_id="write.interleave",
            runtime_id=RUNTIME,
            expected_revision=real_head().revision,
            operation=RegisterCommand(command=register_value),
        )
    )

    readers[0].join(BLOCK_SECONDS)
    assert state["overlap"] is (not locked)
    assert len(results) == 1
    if locked:
        # The check ran after the write and saw the registered STOP only as a pending command.
        assert results[0] is not None


def test_owner_resource_validation_reads_the_head_so_it_takes_the_control_lock(
    make_world: Callable[..., LaneWorld],
) -> None:
    world = make_world("one")
    candidate = _OwnerCandidate(world.resources, lambda: False, None)
    done = threading.Event()

    def validate() -> None:
        candidate._validate_resources()
        done.set()

    with candidate.control_lock:
        thread = threading.Thread(target=validate)
        thread.start()
        assert not done.wait(0.3)
    assert done.wait(BLOCK_SECONDS)
    thread.join(BLOCK_SECONDS)


# ---------------------------------------------------------------------------
# The owner with a real lane: STOP, signal and failure drain; discovery while RUNNING.
# ---------------------------------------------------------------------------


def head_state(owner: OwnerThread) -> str:
    head = owner.head()
    assert head.owner is not None
    return str(head.owner.state)


def stop_registered(owner: OwnerThread, name: str, *, seconds: float = 60.0) -> RuntimeCommand:
    return owner.stop_command(name, seconds=seconds)


def test_owner_dispatches_in_catalog_order_and_discovers_a_submission_registered_while_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    for name in ("one", "two", "three"):
        rt.submit(name)
    owner = OwnerThread(rt, monkeypatch)
    order: list[str] = []
    state = {"active": 0, "max": 0}
    original = fixture_visit.visit_bound_fixture_dispatch

    async def tracked(bound: Any, observation_id: str, **keywords: Any) -> Any:
        state["active"] += 1
        state["max"] = max(state["max"], state["active"])
        order.append(bound.original.intent.submission_receipt.submission_id)
        try:
            return await original(bound, observation_id, **keywords)
        finally:
            state["active"] -= 1

    monkeypatch.setattr(lane_module, "visit_bound_fixture_dispatch", tracked)
    owner.start()
    lane = owner.wait_running()
    _wait_until(lambda: len(order) == 3 and not lane.worker_alive)
    rt.submit("four")
    _wait_until(lambda: len(order) == 4 and not lane.worker_alive)
    owner.stop_command("command.stop1")
    assert owner.finish() == 0

    assert order == ["submission.one", "submission.two", "submission.three", "submission.four"]
    assert state["max"] == 1
    assert [
        item.observation.runner_observation.status for item in observations(owner.resources)
    ] == ["CLOSED"] * 4
    assert head_state(owner) == "STOPPED"
    assert owner.log[-1][0] == "lease_close"


def test_discovery_under_a_held_submission_lock_keeps_the_owner_running_then_proceeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    held: list[sqlite3.Connection] = []

    def lock_before_the_lane(operation: str, phase: str) -> None:
        if (operation, phase) == ("READY", "after"):
            blocker = sqlite3.connect(
                rt.root / "submissions.sqlite",
                timeout=0,
                isolation_level=None,
                check_same_thread=False,
            )
            blocker.execute("BEGIN EXCLUSIVE")
            held.append(blocker)

    owner = OwnerThread(rt, monkeypatch, on_hook=lock_before_the_lane)
    owner.start()
    lane = owner.wait_running()
    scans = {"count": 0}
    original = lane._scan

    def counting(now: float) -> Any:
        scans["count"] += 1
        return original(now)

    monkeypatch.setattr(lane, "_scan", counting)
    try:
        _wait_until(lambda: scans["count"] >= 2)
        assert lane.ledger == {}
        assert lane.failure is None
        assert not lane.admission.closed
        assert head_state(owner) == "RUNNING"
        assert owner.resources.intents.list_intents().summaries == ()
    finally:
        held[0].rollback()
        held[0].close()
    _wait_until(lambda: observations(owner.resources) != [])
    owner.stop_command("command.stop1")
    assert owner.finish() == 0
    assert lane.ledger["submission.one"].state == "RESOLVED"


def test_stop_during_a_gated_visit_closes_admission_after_begin_stop_and_confirms_after_drain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    in_adapter = threading.Event()
    original_execute = FakeProviderAdapter.execute

    async def entered(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        in_adapter.set()
        return await original_execute(self, *args, **kwargs)

    monkeypatch.setattr(FakeProviderAdapter, "execute", entered)
    owner = OwnerThread(
        rt, monkeypatch, seam=FixtureDispatchLaneSeam(execution_gate=asyncio.Event())
    )
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.observations, "register", holder.wrap(owner.resources.observations.register)
    )
    owner.start()
    lane = owner.wait_running()
    assert in_adapter.wait(BLOCK_SECONDS)

    stop = command("command.stop1", "STOP", 1, seconds=2.0)
    result = rt.controller().stop(stop)

    # The controller's synchronous wait is honest: the owner is still draining.
    assert result.wait_status == "TIMED_OUT"
    assert result.command.outcome == "PENDING"
    assert result.inspection.head.owner is not None
    assert result.inspection.head.owner.state == "STOPPING"
    assert holder.entered.wait(BLOCK_SECONDS)
    assert lane.admission.closed
    assert lane.worker_alive
    assert ("CONFIRM_STOP", "before") not in owner.ops()
    assert owner.thread.is_alive()

    holder.release.set()
    assert owner.finish() == 0

    ops = owner.ops()
    assert ops.index(("BEGIN_STOP", "after")) < ops.index(("CONFIRM_STOP", "before"))
    begin_before = next(item for item in owner.log if item[:2] == ("BEGIN_STOP", "before"))
    assert begin_before[2] is False
    confirm_before = next(item for item in owner.log if item[:2] == ("CONFIRM_STOP", "before"))
    assert confirm_before[2] is True and confirm_before[3] is False and confirm_before[4] == []
    assert owner.log[-1][0] == "lease_close" and owner.log[-1][4] == []
    assert head_state(owner) == "STOPPED"
    final = owner.control.get_command("command.stop1")
    assert final is not None and final.outcome == "SUCCEEDED"
    stored = observations(owner.resources)
    assert len(stored) == 1
    assert stored[0].observation.runner_observation.status == "CLOSED"
    assert stored[0].observation.runner_observation.task_state == "CANCELLED"
    assert lane.ledger["submission.one"].state == "RESOLVED"


def test_stop_before_the_dispatch_mark_yields_cancelled_before_dispatch_and_parks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    calls = count_fake(monkeypatch)
    blocker = Blocker(block_call=2)
    monkeypatch.setattr(
        FixtureDispatchAdmission,
        "start_history_admits",
        blocker.wrap(FixtureDispatchAdmission.start_history_admits),
    )
    owner = OwnerThread(rt, monkeypatch)
    owner.start()
    lane = owner.wait_running()
    assert blocker.entered.wait(BLOCK_SECONDS)

    owner.stop_command("command.stop1")
    _wait_until(lambda: lane.admission.closed)
    assert lane.worker_alive
    assert owner.thread.is_alive()
    assert ("CONFIRM_STOP", "before") not in owner.ops()

    blocker.release.set()
    assert owner.finish() == 0

    stored = observations(owner.resources)
    assert [item.observation.runner_observation.status for item in stored] == [
        "CANCELLED_BEFORE_DISPATCH"
    ]
    assert calls == []
    assert lane.ledger["submission.one"].state == "PARKED"
    confirm_before = next(item for item in owner.log if item[:2] == ("CONFIRM_STOP", "before"))
    assert confirm_before[3] is False and confirm_before[4] == []
    assert owner.log[-1][0] == "lease_close"
    assert head_state(owner) == "STOPPED"
    # The parked original is retained and unresolved; a later START parks it (slice R).
    assert len(owner.resources.intents.list_intents().summaries) == 1


def test_expired_unbound_stop_leaves_the_owner_running_with_admission_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    owner = OwnerThread(rt, monkeypatch)
    owner.start()
    lane = owner.wait_running()
    # Hold the owner loop inside its command listing so the STOP expires before it is seen.
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.control, "list_commands", holder.wrap(owner.resources.control.list_commands)
    )
    assert holder.entered.wait(BLOCK_SECONDS)
    expired = owner.stop_command("command.stop-old", seconds=0.3)
    _wait_until(lambda: datetime.now(UTC) >= expired.deadline)
    holder.release.set()
    _wait_until(
        lambda: (
            (record := owner.control.get_command("command.stop-old")) is not None
            and record.outcome != "PENDING"
        )
    )

    assert head_state(owner) == "RUNNING"
    assert not lane.admission.closed
    assert ("BEGIN_STOP", "before") not in owner.ops()
    # The lane still dispatches afterwards.
    rt.submit("one")
    _wait_until(lambda: observations(owner.resources) != [])
    owner.stop_command("command.stop1")
    assert owner.finish() == 0


def test_signal_during_a_blocked_visit_drains_then_requires_recovery_then_releases_the_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    owner = OwnerThread(rt, monkeypatch)
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.observations, "register", holder.wrap(owner.resources.observations.register)
    )
    owner.start()
    lane = owner.wait_running()
    assert holder.entered.wait(BLOCK_SECONDS)

    owner.signal.set()
    _wait_until(lambda: lane.admission.closed)
    assert lane.worker_alive
    assert head_state(owner) == "RUNNING"
    assert ("REQUIRE_RECOVERY", "before") not in owner.ops()

    holder.release.set()
    assert owner.finish() == 2

    ops = owner.ops()
    assert ("REQUIRE_RECOVERY", "after") in ops
    recovery_before = next(item for item in owner.log if item[:2] == ("REQUIRE_RECOVERY", "before"))
    assert recovery_before[3] is False and recovery_before[4] == []
    assert owner.log[-1][0] == "lease_close" and owner.log[-1][4] == []
    assert head_state(owner) == "RECOVERY_REQUIRED"


def test_boundary_failure_during_a_blocked_visit_drains_then_requires_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    owner = OwnerThread(rt, monkeypatch)
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.observations, "register", holder.wrap(owner.resources.observations.register)
    )
    armed = threading.Event()
    fired = threading.Event()
    real_boundary = owner.candidate._check_boundary

    def boundary(identity: Any) -> None:
        if armed.is_set() and not fired.is_set():
            fired.set()
            raise FixtureOwnerError("injected boundary failure")
        real_boundary(identity)

    monkeypatch.setattr(owner.candidate, "_check_boundary", boundary)
    owner.start()
    lane = owner.wait_running()
    assert holder.entered.wait(BLOCK_SECONDS)

    armed.set()
    assert fired.wait(BLOCK_SECONDS)
    _wait_until(lambda: lane.admission.closed)
    assert lane.worker_alive
    assert head_state(owner) == "RUNNING"

    holder.release.set()
    assert owner.finish() == 2

    recovery_before = next(item for item in owner.log if item[:2] == ("REQUIRE_RECOVERY", "before"))
    assert recovery_before[3] is False and recovery_before[4] == []
    assert owner.log[-1][0] == "lease_close" and owner.log[-1][4] == []
    assert head_state(owner) == "RECOVERY_REQUIRED"


def test_signal_and_repeat_stop_during_the_stop_drain_leave_stop_unresolved_for_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    owner = OwnerThread(rt, monkeypatch)
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.observations, "register", holder.wrap(owner.resources.observations.register)
    )
    owner.start()
    lane = owner.wait_running()
    assert holder.entered.wait(BLOCK_SECONDS)

    owner.stop_command("command.stop1")
    _wait_until(lambda: head_state(owner) == "STOPPING" and lane.admission.closed)
    owner.stop_command("command.stop2")
    owner.signal.set()
    assert lane.worker_alive
    assert ("CONFIRM_STOP", "before") not in owner.ops()
    assert ("REQUIRE_RECOVERY", "before") not in owner.ops()

    holder.release.set()
    assert owner.finish() == 2

    assert ("CONFIRM_STOP", "after") not in owner.ops()
    assert head_state(owner) == "RECOVERY_REQUIRED"
    first = owner.control.get_command("command.stop1")
    second = owner.control.get_command("command.stop2")
    assert first is not None and first.outcome != "SUCCEEDED"
    assert second is not None and second.outcome == "PENDING"
    assert owner.log[-1][0] == "lease_close" and owner.log[-1][4] == []


def test_every_owner_return_path_drains_the_lane_before_the_lease_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    owner = OwnerThread(rt, monkeypatch)
    holder = Blocker()
    monkeypatch.setattr(
        owner.resources.observations, "register", holder.wrap(owner.resources.observations.register)
    )
    owner.start()
    lane = owner.wait_running()
    assert holder.entered.wait(BLOCK_SECONDS)

    # An outside writer moves the owner to RECOVERY_REQUIRED; the loop returns without any
    # recovery attempt of its own, so only the final drain stands between worker and lease.
    assert owner.candidate.identity is not None
    owner.control.apply(
        RuntimeControlWriteRequest(
            write_id="write.outside.recovery",
            runtime_id=RUNTIME,
            expected_revision=owner.control.get_head().revision,
            operation=RequireRecovery(
                owner_identity=owner.candidate.identity, reason="outside observation"
            ),
        )
    )
    _wait_until(lambda: lane.admission.closed)
    assert lane.worker_alive
    assert owner.thread.is_alive()
    assert not any(item[0] == "lease_close" for item in owner.log)

    holder.release.set()
    assert owner.finish() == 2
    assert owner.log[-1][0] == "lease_close" and owner.log[-1][4] == []
    assert head_state(owner) == "RECOVERY_REQUIRED"


def test_lane_failure_closes_admission_drains_and_requires_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    owner = OwnerThread(rt, monkeypatch)

    def corrupt(**keywords: Any) -> Any:
        raise StorageCorruptionError("catalog is corrupt")

    monkeypatch.setattr(owner.resources.submissions, "list_submissions", corrupt)
    owner.start()
    lane = owner.wait_running()
    assert owner.finish() == 2

    assert lane.failure == "StorageCorruptionError"
    assert lane.admission.closed
    assert head_state(owner) == "RECOVERY_REQUIRED"
    assert owner.log[-1][0] == "lease_close"
    assert observations(owner.resources) == []


def test_owner_candidate_seam_is_private_and_defaults_to_the_installed_behavior(
    tmp_path: Path,
) -> None:
    import inspect

    from agent_harness.runtime import fixture_owner

    parameters = inspect.signature(_OwnerCandidate.__init__).parameters
    assert parameters["lane_test_seam"].kind is inspect.Parameter.KEYWORD_ONLY
    assert parameters["lane_test_seam"].default is None
    main_source = inspect.getsource(fixture_owner.main)
    internal_source = inspect.getsource(fixture_owner._internal_main)
    assert "lane_test_seam" not in main_source
    assert "lane_test_seam" not in internal_source
    assert "seam" not in inspect.getsource(fixture_owner.FixtureOwnerController)


# ---------------------------------------------------------------------------
# Installed child end to end and real process crash windows.
# ---------------------------------------------------------------------------


def _process_released(controller: FixtureOwnerController) -> bool:
    current = controller.inspect()
    return (
        current.lock_status == "AVAILABLE"
        and current.process is not None
        and current.process.status in ("ABSENT", "DIFFERENT_IDENTITY")
    )


def _stop_if_generation_active(
    controller: FixtureOwnerController, generation: int, command_id: str
) -> None:
    head = controller._resources.control.get_head()
    if (
        head.owner is None
        or head.owner.identity.generation != generation
        or head.owner.state not in ("STARTING", "RUNNING", "STOPPING")
    ):
        return
    try:
        controller.stop(command(command_id, "STOP", generation, seconds=20.0))
    except Exception:
        return
    for child in controller._children:
        if child.poll() is None:
            try:
                child.wait(timeout=20.0)
            except subprocess.TimeoutExpired:
                continue


def test_installed_child_dispatches_audited_work_across_retained_history_restart(
    tmp_path: Path,
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one", 1)
    rt.submit("two", 2)
    controller = rt.controller()

    started = controller.start(command("command.start1", "START", 0, seconds=10.0))
    assert started.command.outcome == "SUCCEEDED"
    assert started.spawned_candidate is True
    resources = controller._resources
    _wait_until(lambda: len(resources.observations.list_observations().summaries) == 2, seconds=90)

    summaries = resources.intents.list_intents().summaries
    assert {item.receipt.submission_id for item in summaries} == {
        "submission.one",
        "submission.two",
    }
    stored = observations(resources)
    revisions = {}
    for item in stored:
        assert item.observation.runner_observation.status == "CLOSED"
        original = item.observation.original.intent
        revisions[original.submission_receipt.submission_id] = original.prepared_project_revision
        assert original.owner_identity.generation == 1
        assert item.observation.observer_identity == original.owner_identity
    assert revisions == {"submission.one": 1, "submission.two": 2}

    stopped = controller.stop(command("command.stop1", "STOP", 1, seconds=20.0))
    assert stopped.command.outcome == "SUCCEEDED"
    assert stopped.inspection.head.owner is not None
    assert stopped.inspection.head.owner.state == "STOPPED"
    _wait_until(lambda: _process_released(controller))

    for item in stored:
        audit = audit_observation(resources, item.observation.observation_id)
        assert audit.support == "JOURNAL_CLOSURE"
        assert audit.claimed_status == "CLOSED"

    before = (
        resources.intents.list_intents().summaries,
        observations(resources),
    )
    try:
        new_submission = rt.submit("three", 1)
        # The controller's synchronous wait is bounded (5 s) while the child repeats the
        # retained-history assessment at three control boundaries, so the immediate result may
        # still be PENDING. The durable outcome is asserted strictly below.
        restarted = controller.start(command("command.start2", "START", 1, seconds=60.0))
        assert restarted.command.outcome in ("PENDING", "SUCCEEDED")
        _wait_command_settled(resources, "command.start2")
        restarted_command = resources.control.get_command("command.start2")
        restarted_inspection = controller.inspect()
        assert restarted_command is not None and restarted_command.outcome == "SUCCEEDED"
        assert restarted_inspection.head.owner is not None
        assert restarted_inspection.head.owner.identity.generation == 2
        _wait_until(
            lambda: len(resources.observations.list_observations().summaries) == 3,
            seconds=90,
        )
        after_intents = resources.intents.list_intents().summaries
        after_observations = observations(resources)
        assert after_intents[:2] == before[0]
        assert after_observations[:2] == before[1]
        assert after_observations[2].observation.original.receipt.submission_id == new_submission
        assert after_observations[2].observation.observer_identity.generation == 2
        stopped_again = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
        assert stopped_again.command.outcome == "SUCCEEDED"
    finally:
        _stop_if_generation_active(controller, 2, "command.stop2.cleanup")


@pytest.mark.parametrize(
    ("scenario", "task_state"),
    [("TRANSIENT_FAILURE", "FAILED"), ("CANCELLATION", "CANCELLED")],
)
def test_verified_failed_and_cancelled_closures_are_settled_for_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Any,
    task_state: str,
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("terminal")
    owner = OwnerThread(rt, monkeypatch, seam=FixtureDispatchLaneSeam(scenario=scenario))
    owner.start()
    owner.wait_running()
    _wait_until(lambda: len(owner.resources.observations.list_observations().summaries) == 1)
    owner.stop_command("command.stop1")
    assert owner.finish() == 0

    stored = observations(owner.resources)[0]
    assert stored.observation.runner_observation.task_state == task_state
    with owner.resources.preparer.prepare("submission.terminal") as prepared:
        task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        task = task_resources.tasks.get_task(
            TaskKey(project_id=prepared.spec.task.project_id, task_id=prepared.spec.task.task_id)
        )
        assert task is not None and task.task.state == task_state

    lease = LocalOwnerLock(rt.root).acquire()
    try:
        assessment = assess_fixture_restart(owner.resources, lease, fixture_test_only=True)
    finally:
        lease.close()
    assert assessment.settled_submission_ids == ("submission.terminal",)


CRASH_SCRIPT = """
import os
import signal
import sys
from pathlib import Path

import agent_harness.runtime.fixture_dispatch_lane as lane
from agent_harness.runtime.fixture_owner import _OwnerCandidate
from agent_harness.runtime.fixture_resources import open_fixture_runtime_resources

root, runtime_id, command_id, window = sys.argv[1:5]
resources = open_fixture_runtime_resources(Path(root), runtime_id, fixture_test_only=True)


def die(*args, **keywords):
    os.kill(os.getpid(), signal.SIGKILL)


if window == "after_intent":
    lane.visit_bound_fixture_dispatch = die
elif window == "after_dispatched":
    from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore

    mark_dispatched = SQLiteProviderInvocationStore.mark_dispatched

    def marked(self, key):
        mark_dispatched(self, key)
        die()

    SQLiteProviderInvocationStore.mark_dispatched = marked
else:
    resources.observations.register = die
raise SystemExit(_OwnerCandidate(resources, lambda: False, None).run(command_id))
"""


@pytest.mark.parametrize("window", ["after_intent", "after_dispatched", "after_runner"])
def test_crash_windows_park_uncertain_work_and_recover_verified_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, window: str
) -> None:
    rt = build_runtime(tmp_path)
    rt.submit("one")
    controller = rt.controller()
    resources = controller._resources
    register(
        SQLiteRuntimeControlStore(
            rt.root / "runtime-control.sqlite", RUNTIME, mode="FIXTURE_DISPATCH"
        ),
        command("command.start1", "START", 0),
    )
    process = subprocess.Popen(
        [sys.executable, "-I", "-c", CRASH_SCRIPT, str(rt.root), RUNTIME, "command.start1", window],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    assert process.wait(BLOCK_SECONDS) == -9

    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    assert observe_process(head.owner.process).status == "ABSENT"
    intents_before = resources.intents.list_intents().summaries
    observations_before = resources.observations.list_observations().summaries
    assert len(intents_before) == 1
    assert observations_before == ()
    task_dirs = list((rt.root / "fixture-tasks-v1").iterdir())
    assert len(task_dirs) == 1
    names = {path.name for path in task_dirs[0].iterdir()}
    assert ("execution.sqlite" in names) is (window in ("after_dispatched", "after_runner"))
    settled_facts = None
    if window == "after_runner":
        with resources.preparer.prepare("submission.one") as prepared:
            task_resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
            spec = prepared.spec
            task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
            settled_facts = (
                task_resources.tasks.get_task(task_key),
                task_resources.runs.get_run_bundle(spec.scope),
                task_resources.invocations.get_invocation_for_attempt(
                    spec.scope, spec.run.attempts[0].attempt_id
                ),
            )

    children: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def capture(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        child = real_popen(*args, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr("agent_harness.runtime.fixture_owner.subprocess.Popen", capture)
    later = controller.start(command("command.start2", "START", 1, seconds=60.0))
    try:
        assert later.spawned_candidate is True
        assert len(children) == 1
        _wait_command_settled(resources, "command.start2")
        record = resources.control.get_command("command.start2")
        assert record is not None
        if window in ("after_intent", "after_dispatched"):
            # Slice R: the unresolved original is parked, START succeeds with a new generation.
            assert record.outcome == "SUCCEEDED"
            assert record.acknowledged_by is not None
            assert record.acknowledged_by.generation == 2
            current = resources.control.get_head()
            assert current.owner is not None and current.owner.identity.generation == 2
            with resources.preparer.prepare("submission.one") as prepared:
                spec = prepared.spec
                if window == "after_intent":
                    # Nothing was created for the parked original in the new generation.
                    assert {path.name for path in task_dirs[0].iterdir()} == names
                    assert "execution.sqlite" not in names
                else:
                    task_resources = open_existing_fixture_task_resources(
                        prepared, fixture_test_only=True
                    )
                    invocation = task_resources.invocations.get_invocation_for_attempt(
                        spec.scope, spec.run.attempts[0].attempt_id
                    )
                    assert invocation is not None
                    assert invocation.phase == "DISPATCHED" and invocation.receipt is None
                    # No terminal Task or Run was invented for the uncertain invocation.
                    task = task_resources.tasks.get_task(
                        TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
                    )
                    run = task_resources.runs.get_run_bundle(spec.scope)
                    assert task is not None and task.closure is None
                    assert task.task.state not in ("COMPLETED", "FAILED", "CANCELLED")
                    assert run is not None
                    assert run.bundle.run.state not in ("COMPLETED", "FAILED", "CANCELLED")
            stopped = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
            assert stopped.command.outcome == "SUCCEEDED"
            assert children[0].wait(BLOCK_SECONDS) == 0
        else:
            assert record.outcome == "SUCCEEDED"
            assert record.acknowledged_by is not None
            assert record.acknowledged_by.generation == 2
            current = resources.control.get_head()
            assert current.owner is not None and current.owner.identity.generation == 2
            with resources.preparer.prepare("submission.one") as prepared:
                task_resources = open_existing_fixture_task_resources(
                    prepared, fixture_test_only=True
                )
                spec = prepared.spec
                task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
                assert settled_facts == (
                    task_resources.tasks.get_task(task_key),
                    task_resources.runs.get_run_bundle(spec.scope),
                    task_resources.invocations.get_invocation_for_attempt(
                        spec.scope, spec.run.attempts[0].attempt_id
                    ),
                )
            stopped = controller.stop(command("command.stop2", "STOP", 2, seconds=20.0))
            assert stopped.command.outcome == "SUCCEEDED"
            assert children[0].wait(BLOCK_SECONDS) == 0
    finally:
        _stop_if_generation_active(controller, 2, "command.stop2.cleanup")
    assert resources.intents.list_intents().summaries == intents_before
    assert resources.observations.list_observations().summaries == observations_before
