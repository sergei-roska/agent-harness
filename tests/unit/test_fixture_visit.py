from __future__ import annotations

import ast
import asyncio
import dataclasses
import fcntl
import inspect
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fixture_task_specs import ForbiddenAdapter
from test_fixture_dispatch_binding import NOW, _control, _stored_submission
from test_fixture_preparation import _seed_source, _spec, _submit
from test_fixture_runtime_resources import _provision

import agent_harness.core.fixture_task as fixture_task_module
import agent_harness.runtime as runtime_package
import agent_harness.runtime.fixture_visit as module
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.control_plane import fixture_preparation, fixture_submissions
from agent_harness.control_plane.fixture_dispatch_binding import (
    BoundFixtureDispatchIntent,
    FixtureDispatchBindingInvalidInput,
)
from agent_harness.core.fixture_task import run_fixture_task
from agent_harness.core.offline_run import OfflineRunDriver, _root_lock
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResources,
    open_fixture_runtime_resources,
)
from agent_harness.runtime.fixture_visit import (
    FixtureDispatchAdmission,
    FixtureDispatchVisit,
    FixtureDispatchVisitConflict,
    FixtureDispatchVisitError,
    FixtureDispatchVisitInvalidInput,
    FixtureDispatchVisitNotAdmitted,
    visit_bound_fixture_dispatch,
)
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalOwnerUnavailable,
)
from agent_harness.state.dispatch import FixtureDispatchIntent
from agent_harness.state.dispatch_observations import DispatchObservationConflict
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RegisterCommand,
    RequireRecovery,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
from agent_harness.state.tasks import TaskKey

RUNTIME = "runtime.prepare"
RUNNER_LOCK = ".agent-harness-fixture-task.lock"
BRIDGE_LOCK = ".agent-harness-offline-run.lock"


def _clock() -> datetime:
    return NOW


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fixture_submissions, "_utc_now", lambda: NOW)
    monkeypatch.setattr(fixture_preparation, "_utc_now", lambda: NOW)


@dataclasses.dataclass
class World:
    """A real provisioned Runtime root with a live RUNNING generation and a held lease."""

    root: Path
    resources: FixtureRuntimeResources
    lease: LocalOwnerLock
    owner: RuntimeOwnerIdentity
    intent: FixtureDispatchIntent
    spec: Any

    def admission(self, **keywords: Any) -> FixtureDispatchAdmission:
        return FixtureDispatchAdmission(
            self.resources, self.lease, self.owner, fixture_test_only=True, **keywords
        )

    @contextmanager
    def bind(self) -> Iterator[BoundFixtureDispatchIntent]:
        with self.resources.binder.bind(self.intent, fixture_test_only=True) as bound:
            yield bound

    @property
    def task_root(self) -> Path:
        return self.root / self.intent.relative_task_root

    def writer(self) -> SQLiteRuntimeControlStore:
        return SQLiteRuntimeControlStore(
            self.root / "runtime-control.sqlite", RUNTIME, mode="FIXTURE_DISPATCH", clock=_clock
        )


@pytest.fixture
def make_world(tmp_path: Path) -> Iterator[Callable[..., World]]:
    leases: list[LocalOwnerLock] = []

    def build(*, revision: int = 1, spec: Any = None) -> World:
        root = tmp_path / "runtime"
        _provision(root, runtime_id=RUNTIME)
        spec = _spec(revision) if spec is None else spec
        configuration = _seed_source(root / "configuration.sqlite", spec)
        submission_id = f"submission.visit{revision}"
        _submit(root, configuration, spec, submission_id)
        _, owner, control_revision = _control(root / "runtime-control.sqlite")
        lease = LocalOwnerLock(root).acquire()
        leases.append(lease)
        resources = open_fixture_runtime_resources(root, RUNTIME, fixture_test_only=True)
        with resources.preparer.prepare(submission_id) as prepared:
            result = prepared.result
        stored = _stored_submission(root, configuration, spec, submission_id)
        intent = FixtureDispatchIntent(
            test_only=True,
            intent_id=f"intent.visit{revision}",
            submission_receipt=stored.receipt,
            owner_identity=owner,
            control_revision=control_revision,
            start_command_id="command.start",
            requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
            spec_sha256=result.spec_sha256,
            history_sha256=result.history_sha256,
            prepared_project_revision=revision,
            snapshot_id=result.snapshot_id,
            relative_task_root=result.relative_task_root,
        )
        return World(root, resources, lease, owner, intent, spec)

    yield build
    for lease in leases:
        lease.close()


def spec_with(*, actions: int = 1, timeout: int | None = None) -> Any:
    spec = _spec(1)
    data = spec.model_dump(mode="python")
    plan = data["invocation_plan"]
    plan["actions"] = list(plan["actions"])
    data["run"]["actions"] = list(data["run"]["actions"])
    run_actions = data["run"]["actions"]
    for index in range(1, actions):
        extra = {**plan["actions"][0], "action_id": f"action.extra{index}"}
        plan["actions"].append(extra)
        run_actions.append({**run_actions[0], "intent": extra})
    if timeout is not None:
        plan["request"]["timeout_seconds"] = timeout
    return type(spec).model_validate(data)


def write(control: SQLiteRuntimeControlStore, write_id: str, operation: Any) -> None:
    control.apply(
        RuntimeControlWriteRequest(
            write_id=write_id,
            runtime_id=RUNTIME,
            expected_revision=control.get_head().revision,
            operation=operation,
        )
    )


def command(command_id: str, operation: str, target_generation: int) -> RuntimeCommand:
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME,
        actor_ref="actor.prepare",
        operation=operation,  # type: ignore[arg-type]
        target_generation=target_generation,
        requested_at=NOW,
        deadline=NOW + timedelta(minutes=1),
    )


def begin_stop(world: World) -> None:
    control = world.writer()
    stop = RegisterCommand(command=command("command.stop", "STOP", 1))
    write(control, "write.stop.register", stop)
    write(
        control,
        "write.stop.begin",
        BeginStop(command_id="command.stop", owner_identity=world.owner),
    )


def next_generation(world: World) -> RuntimeOwnerIdentity:
    begin_stop(world)
    control = world.writer()
    confirm = ConfirmStop(command_id="command.stop", owner_identity=world.owner)
    write(control, "write.stop.confirm", confirm)
    start = RegisterCommand(command=command("command.start2", "START", 1))
    write(control, "write.start2.register", start)
    owner = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=2, owner_token="f" * 64)
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=42, start_time_ticks=9
    )
    claim = ClaimStart(command_id="command.start2", owner_identity=owner, process_identity=process)
    write(control, "write.start2.claim", claim)
    write(control, "write.start2.ready", Ready(command_id="command.start2", owner_identity=owner))
    return owner


def listing(root: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(root.iterdir()) if path.is_file()}


@dataclasses.dataclass
class Calls:
    fake: int = 0
    effects: list[str] = dataclasses.field(default_factory=list)


def count_fake(monkeypatch: pytest.MonkeyPatch) -> Calls:
    calls = Calls()
    original_execute = FakeProviderAdapter.execute
    original_effect = FakeProviderAdapter._simulate_effect

    async def counting(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        calls.fake += 1
        return await original_execute(self, *args, **kwargs)

    def effect(self: FakeProviderAdapter, intent: Any) -> None:
        calls.effects.append(intent.action_id)
        original_effect(self, intent)

    monkeypatch.setattr(FakeProviderAdapter, "execute", counting)
    monkeypatch.setattr(FakeProviderAdapter, "_simulate_effect", effect)
    return calls


@contextmanager
def no_runner_io(world: World, monkeypatch: pytest.MonkeyPatch, calls: Calls) -> Iterator[None]:
    """Everything a refused visit must leave untouched: runner, Task files, records."""

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("runner or Task resources were reached")

    monkeypatch.setattr(module, "run_fixture_task", forbidden)
    monkeypatch.setattr(module, "open_existing_fixture_task_resources", forbidden)
    before = listing(world.task_root)
    yield
    assert listing(world.task_root) == before
    assert calls.fake == 0
    assert world.resources.observations.get_observation("observation.visit1") is None
    assert world.resources.observations.list_observations().summaries == ()


def task_stores(world: World) -> dict[str, Any]:
    driver = OfflineRunDriver(world.task_root, fixture_test_only=True)
    content = SQLiteArtifactContentStore(world.task_root / "artifacts.sqlite")
    return {
        "driver": driver,
        "tasks": SQLiteTaskStore(
            world.task_root / "tasks.sqlite",
            driver.configuration_store,
            driver.execution_store,
            invocation_history=driver.invocation_store,
            content_store=content,
        ),
    }


def task_head(world: World) -> Any:
    key = TaskKey(project_id=world.spec.task.project_id, task_id=world.spec.task.task_id)
    return task_stores(world)["tasks"].get_task(key)


def run_head(world: World) -> Any:
    return task_stores(world)["driver"].execution_store.get_run_bundle(world.spec.scope)


def invocation(world: World) -> Any:
    store: SQLiteProviderInvocationStore = task_stores(world)["driver"].invocation_store
    record = store.get_invocation(world.spec.invocation_plan.key)
    assert record is not None
    return record


def response(world: World) -> Any:
    record = invocation(world)
    assert record.phase == "RECEIVED" and record.receipt is not None
    return record.receipt.response


async def visit(
    world: World,
    bound: BoundFixtureDispatchIntent,
    admission: FixtureDispatchAdmission,
    observation_id: str = "observation.visit1",
    **keywords: Any,
) -> FixtureDispatchVisit:
    return await visit_bound_fixture_dispatch(
        bound,
        observation_id,
        resources=world.resources,
        admission=admission,
        fixture_test_only=True,
        **keywords,
    )


class Probe:
    """Records which threads are inside a wrapped callable and can block one call."""

    def __init__(self, *, block_call: int | None = None) -> None:
        self.block_call = block_call
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        self.active: set[int] = set()
        self._lock = threading.Lock()

    def wrap(self, function: Callable[..., Any]) -> Callable[..., Any]:
        def probed(*args: Any, **kwargs: Any) -> Any:
            with self._lock:
                self.calls += 1
                number = self.calls
                self.active.add(threading.get_ident())
            try:
                if number == self.block_call:
                    self.entered.set()
                    if not self.release.wait(timeout=20):
                        raise TimeoutError("probe release was not signaled")
                return function(*args, **kwargs)
            finally:
                with self._lock:
                    self.active.discard(threading.get_ident())
                if number == self.block_call:
                    self.finished.set()

        return probed

    def drained(self) -> bool:
        return self.finished.is_set() and not self.active


async def cancel_while_blocked(task: asyncio.Task[Any], probe: Probe, *, cancels: int = 1) -> None:
    assert await asyncio.to_thread(probe.entered.wait, 10)
    for _ in range(cancels):
        task.cancel()
        await asyncio.sleep(0)
    assert not task.done()
    assert not probe.finished.is_set()
    probe.release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert probe.drained()


def stored_claim(world: World, observation_id: str = "observation.visit1") -> Any:
    stored = world.resources.observations.get_observation(observation_id)
    assert stored is not None
    return stored.observation.runner_observation


def pass_first_then(
    real: Callable[..., Any], replacement: Callable[..., Any]
) -> Callable[..., Any]:
    """The binding re-reads history first; the visit's boundary 1 is every later call."""
    seen = [0]

    def selected(*args: Any, **kwargs: Any) -> Any:
        seen[0] += 1
        return real(*args, **kwargs) if seen[0] == 1 else replacement(*args, **kwargs)

    return selected


# ---------------------------------------------------------------------------
# Happy path, result shape, exports
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("revision", [1, 2])
async def test_real_bound_original_visit_closes_registers_and_audits(
    make_world: Callable[..., World], revision: int
) -> None:
    world = make_world(revision=revision)
    admission = world.admission()
    with world.bind() as bound:
        result = await visit(world, bound, admission)
        assert isinstance(result, FixtureDispatchVisit)
        assert result.runner_observation.status == "CLOSED"
        assert result.runner_observation.task_state == "COMPLETED"
        assert result.audit.support == "JOURNAL_CLOSURE"
        assert result.audit.claimed_status == "CLOSED"
        assert result.audit.observation_receipt == result.observation.receipt
        observation = result.observation.observation
        assert observation.original == bound.original
        assert observation.observer_identity == world.owner
        assert observation.start_command_id == "command.start"
        assert observation.control_revision == world.resources.control.get_head().revision
        assert observation.runner_observation.status == "CLOSED"
        assert bound.original.intent.prepared_project_revision == revision
        retained = world.resources.observations.get_observation("observation.visit1")
        assert retained == result.observation
        bound.validate()
    assert not admission.closed
    world.resources.validate()
    world.lease.validate()


def test_result_and_errors_are_in_process_types_with_direct_module_exports_only() -> None:
    assert dataclasses.is_dataclass(FixtureDispatchVisit)
    assert [field.name for field in dataclasses.fields(FixtureDispatchVisit)] == [
        "runner_observation",
        "observation",
        "audit",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(FixtureDispatchVisit.__new__(FixtureDispatchVisit), "audit", None)
    for name in (
        "FixtureDispatchVisitInvalidInput",
        "FixtureDispatchVisitNotAdmitted",
        "FixtureDispatchVisitConflict",
    ):
        assert issubclass(getattr(module, name), FixtureDispatchVisitError)
    for name in module.__all__:
        assert name not in runtime_package.__all__
        assert not hasattr(runtime_package, name)
    parameters = inspect.signature(visit_bound_fixture_dispatch).parameters
    assert list(parameters) == [
        "bound",
        "observation_id",
        "resources",
        "admission",
        "cancellation",
        "scenario",
        "execution_gate",
        "user_cancellation",
        "fixture_test_only",
    ]
    assert not {"adapter", "authorizer", "clock", "path", "state_directory", "store"} & set(
        parameters
    )


# ---------------------------------------------------------------------------
# Input gates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutation",
    [
        {"fixture_test_only": False},
        {"fixture_test_only": 1},
        {"observation_id": "Bad Id"},
        {"observation_id": 7},
        {"scenario": "NOPE"},
        {"scenario": 3},
        {"cancellation": object()},
        {"execution_gate": object()},
        {"bound": object()},
        {"resources": object()},
        {"admission": object()},
    ],
)
async def test_input_gates_run_before_any_io(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, mutation: dict[str, Any]
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    with world.bind() as bound, no_runner_io(world, monkeypatch, calls):
        arguments: dict[str, Any] = {
            "bound": bound,
            "observation_id": "observation.visit1",
            "resources": world.resources,
            "admission": admission,
            "fixture_test_only": True,
        }
        arguments.update(mutation)
        bound_value = arguments.pop("bound")
        observation_id = arguments.pop("observation_id")
        with pytest.raises(FixtureDispatchVisitInvalidInput):
            await visit_bound_fixture_dispatch(bound_value, observation_id, **arguments)


async def test_admission_must_belong_to_the_same_resources_object(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    other = open_fixture_runtime_resources(world.root, RUNTIME, fixture_test_only=True)
    foreign = FixtureDispatchAdmission(other, world.lease, world.owner, fixture_test_only=True)
    with world.bind() as bound, no_runner_io(world, monkeypatch, calls):
        with pytest.raises(FixtureDispatchVisitInvalidInput, match="admission does not belong"):
            await visit(world, bound, foreign)


@pytest.mark.parametrize(
    "arguments",
    [
        {"fixture_test_only": False},
        {"fixture_test_only": 1},
        {"resources": object()},
        {"lease": object()},
        {"owner": object()},
        {"owner_runtime": "runtime.other"},
        {"control_lock": threading.RLock()},
        {"control_lock": object()},
        {"control_lock": "lock"},
    ],
)
def test_admission_constructor_gates(
    make_world: Callable[..., World], arguments: dict[str, Any]
) -> None:
    world = make_world()
    values: dict[str, Any] = {
        "resources": world.resources,
        "lease": world.lease,
        "owner": world.owner,
        "fixture_test_only": True,
    }
    runtime = arguments.get("owner_runtime")
    if runtime is not None:
        values["owner"] = world.owner.model_copy(update={"runtime_id": runtime})
    values.update({key: value for key, value in arguments.items() if key != "owner_runtime"})
    with pytest.raises(FixtureDispatchVisitInvalidInput):
        FixtureDispatchAdmission(
            values.pop("resources"), values.pop("lease"), values.pop("owner"), **values
        )


def test_admission_accepts_a_real_lock_and_does_no_io_in_the_constructor(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the constructor performed IO")

    monkeypatch.setattr(world.lease, "validate", forbidden)
    monkeypatch.setattr(FixtureRuntimeResources, "validate", forbidden)
    monkeypatch.setattr(world.resources.control, "get_head", forbidden)
    admission = world.admission(control_lock=threading.Lock())
    assert not admission.closed


# ---------------------------------------------------------------------------
# Admission latch and check()
# ---------------------------------------------------------------------------


def test_running_head_without_start_command_is_admitted(make_world: Callable[..., World]) -> None:
    world = make_world()
    head = world.resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    assert head.start_command is None and head.stop_command is None
    admission = world.admission()
    assert admission.check() == head
    assert not admission.closed


def test_lost_lease_latches(make_world: Callable[..., World]) -> None:
    world = make_world()
    admission = world.admission()
    world.lease.close()
    assert admission.check() is None
    assert admission.closed
    assert admission.check() is None


def test_lost_lease_exclusivity_latches(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()

    def contended() -> None:
        raise LocalOwnerLockContended("owner lock lease is no longer exclusive")

    monkeypatch.setattr(world.lease, "validate", contended)
    assert admission.check() is None
    assert admission.closed


@pytest.mark.parametrize("failure", ["lease", "resources", "head"])
def test_non_definitive_failures_return_none_without_latching(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    world = make_world()
    admission = world.admission()

    def busy(*args: Any, **kwargs: Any) -> Any:
        raise StorageUnavailable("control is busy")

    def unavailable() -> None:
        raise LocalOwnerUnavailable("owner lock validation failed")

    with monkeypatch.context() as patch:
        if failure == "lease":
            patch.setattr(world.lease, "validate", unavailable)
        elif failure == "resources":
            patch.setattr(FixtureRuntimeResources, "validate", busy)
        else:
            patch.setattr(world.resources.control, "get_head", busy)
        assert admission.check() is None
        assert not admission.closed
    assert admission.check() is not None


def test_recovery_required_owner_latches(make_world: Callable[..., World]) -> None:
    world = make_world()
    admission = world.admission()
    reason = "recovery for the latch test"
    operation = RequireRecovery(owner_identity=world.owner, reason=reason)
    write(world.writer(), "write.recovery", operation)
    head = world.resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert admission.check() is None
    assert admission.closed


def test_recovery_only_flag_alone_latches(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    flagged = world.resources.control.get_head().model_copy(update={"recovery_only": True})
    monkeypatch.setattr(world.resources.control, "get_head", lambda: flagged)
    assert admission.check() is None
    assert admission.closed


def test_bound_stop_and_stopping_owner_latch(make_world: Callable[..., World]) -> None:
    world = make_world()
    admission = world.admission()
    begin_stop(world)
    head = world.resources.control.get_head()
    assert head.stop_command is not None and head.owner is not None
    assert head.owner.state == "STOPPING"
    assert admission.check() is None
    assert admission.closed


def test_bound_stop_command_alone_latches(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    begin_stop(world)
    real = world.resources.control.get_head()
    assert real.owner is not None and real.stop_command is not None
    running = real.model_copy(update={"owner": real.owner.model_copy(update={"state": "RUNNING"})})
    monkeypatch.setattr(world.resources.control, "get_head", lambda: running)
    assert admission.check() is None
    assert admission.closed


def test_later_owner_generation_latches_the_older_admission(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    admission = world.admission()
    next_generation(world)
    assert admission.check() is None
    assert admission.closed


def test_close_is_idempotent_and_never_takes_the_control_lock(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    control_lock = threading.Lock()
    admission = world.admission(control_lock=control_lock)
    outcome: list[bool] = []

    def close_while_locked() -> None:
        admission.close()
        admission.close()
        outcome.append(admission.closed)

    with control_lock:
        thread = threading.Thread(target=close_while_locked)
        thread.start()
        thread.join(timeout=10)
        assert not thread.is_alive()
    assert outcome == [True]


async def test_registration_after_close_sets_the_event_and_close_wakes_registered_events(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    admission = world.admission()
    loop = asyncio.get_running_loop()
    early = asyncio.Event()
    admission._register(early, loop)
    assert not early.is_set()
    await asyncio.to_thread(admission.close)
    await asyncio.wait_for(early.wait(), timeout=10)
    late = asyncio.Event()
    admission._register(late, loop)
    assert late.is_set()
    admission._deregister(early)
    admission._deregister(late)
    assert admission._registered == []


def test_close_suppresses_a_closed_registered_loop(make_world: Callable[..., World]) -> None:
    world = make_world()
    admission = world.admission()
    loop = asyncio.new_event_loop()
    admission._register(asyncio.Event(), loop)
    loop.close()
    admission.close()
    assert admission.closed


def test_check_holds_the_control_lock_only_around_validate_and_head_reads(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    control_lock = threading.Lock()
    admission = world.admission(control_lock=control_lock)
    seen: list[tuple[str, bool]] = []
    real_validate = world.resources.validate
    real_head = world.resources.control.get_head
    real_lease = world.lease.validate

    def validate(self: Any) -> None:
        seen.append(("resources", control_lock.locked()))
        real_validate()

    def head() -> Any:
        seen.append(("head", control_lock.locked()))
        return real_head()

    def lease() -> None:
        seen.append(("lease", control_lock.locked()))
        real_lease()

    monkeypatch.setattr(FixtureRuntimeResources, "validate", validate)
    monkeypatch.setattr(world.resources.control, "get_head", head)
    monkeypatch.setattr(world.lease, "validate", lease)
    assert admission.check() is not None
    # resources.validate() itself reads the head, then check() reads it again.
    assert seen == [("lease", False), ("resources", True), ("head", True), ("head", True)]
    assert not control_lock.locked()


def test_check_blocks_while_another_thread_holds_the_control_lock(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    control_lock = threading.Lock()
    admission = world.admission(control_lock=control_lock)
    reached = threading.Event()
    started = threading.Event()
    real_validate = world.resources.validate

    def validate(self: Any) -> None:
        reached.set()
        real_validate()

    monkeypatch.setattr(FixtureRuntimeResources, "validate", validate)
    results: list[Any] = []

    def run_check() -> None:
        started.set()
        results.append(admission.check())

    with control_lock:
        thread = threading.Thread(target=run_check)
        thread.start()
        assert started.wait(10)
        assert not reached.wait(0.3)
        assert thread.is_alive()
    assert reached.wait(10)
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert results and results[0] is not None
    assert not control_lock.locked()


def test_control_lock_is_released_after_a_failing_head_read(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    control_lock = threading.Lock()
    admission = world.admission(control_lock=control_lock)

    def broken() -> Any:
        raise StorageUnavailable("control is busy")

    monkeypatch.setattr(world.resources.control, "get_head", broken)
    assert admission.check() is None
    assert not control_lock.locked()


# ---------------------------------------------------------------------------
# Offload primitive
# ---------------------------------------------------------------------------


async def test_offload_returns_values_and_propagates_exceptions() -> None:
    assert await module._offload(lambda: 41 + 1) == 42

    def boom() -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await module._offload(boom)


@pytest.mark.parametrize("cancels", [1, 3])
@pytest.mark.parametrize("fails", [False, True])
async def test_offload_drains_the_thread_before_reraising_cancellation(
    cancels: int, fails: bool
) -> None:
    probe = Probe(block_call=1)

    def work() -> None:
        if fails:
            raise ValueError("raised during the drain")

    wrapped = probe.wrap(work)
    task = asyncio.create_task(module._offload(lambda: wrapped()))
    await cancel_while_blocked(task, probe, cancels=cancels)


# ---------------------------------------------------------------------------
# Boundary 1 refusals
# ---------------------------------------------------------------------------


async def test_closed_latch_refuses_at_boundary_one(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    admission.close()
    with world.bind() as bound, no_runner_io(world, monkeypatch, calls):
        with pytest.raises(FixtureDispatchVisitNotAdmitted):
            await visit(world, bound, admission)


@pytest.mark.parametrize(
    ("state", "latches"),
    [
        ("lease", True),
        ("recovery_only", True),
        ("stopping", True),
        ("other_owner", True),
        ("busy_head", False),
        ("busy_resources", False),
    ],
)
async def test_boundary_one_refuses_without_runner_task_files_or_records(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, state: str, latches: bool
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()

    def busy(*args: Any, **kwargs: Any) -> Any:
        raise StorageUnavailable("control is busy")

    def lost() -> None:
        raise LocalOwnerLockContended("lease lost")

    with world.bind() as bound, no_runner_io(world, monkeypatch, calls):
        if state == "lease":
            monkeypatch.setattr(world.lease, "validate", lost)
        elif state == "recovery_only":
            reason = "recovery for the visit test"
            write(
                world.writer(),
                "write.recovery",
                RequireRecovery(owner_identity=world.owner, reason=reason),
            )
        elif state == "stopping":
            begin_stop(world)
        elif state == "other_owner":
            next_generation(world)
        elif state == "busy_head":
            monkeypatch.setattr(world.resources.control, "get_head", busy)
        else:
            monkeypatch.setattr(FixtureRuntimeResources, "validate", busy)
        with pytest.raises(FixtureDispatchVisitNotAdmitted):
            await visit(world, bound, admission)
    assert admission.closed is latches


def history_mutations() -> dict[str, Callable[[Any], Any]]:
    other = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=1, owner_token="d" * 64)

    def command_change(**changes: Any) -> Callable[[Any], Any]:
        def mutate(history: Any) -> Any:
            record = history.command.record
            changed = record.model_copy(
                update={"command": record.command.model_copy(update=changes)}
            )
            revision = history.command.model_copy(update={"record": changed})
            return history.model_copy(update={"command": revision})

        return mutate

    def record_change(**changes: Any) -> Callable[[Any], Any]:
        def mutate(history: Any) -> Any:
            changed = history.command.record.model_copy(update=changes)
            revision = history.command.model_copy(update={"record": changed})
            return history.model_copy(update={"command": revision})

        return mutate

    def owner_change(history: Any) -> Any:
        record = history.owner.record.model_copy(update={"identity": other})
        return history.model_copy(
            update={"owner": history.owner.model_copy(update={"record": record})}
        )

    return {
        "missing": lambda history: None,
        "command_id": lambda history: history.model_copy(update={"command_id": "command.other"}),
        "generation": lambda history: history.model_copy(update={"owner_generation": 2}),
        "revision": lambda history: history.model_copy(update={"revision": history.revision + 1}),
        "operation": command_change(operation="STOP"),
        "target_generation": command_change(target_generation=1),
        "record_command_id": command_change(command_id="command.other"),
        "outcome": record_change(outcome="PENDING"),
        "runtime_state": record_change(runtime_state="STOPPING"),
        "acknowledged_by": record_change(acknowledged_by=other),
        "owner_identity": owner_change,
        "no_command": lambda history: history.model_copy(update={"command": None}),
        "no_owner": lambda history: history.model_copy(update={"owner": None}),
    }


@pytest.mark.parametrize("name", sorted(history_mutations()))
async def test_start_history_mismatch_is_not_admitted_without_latch_or_runner_io(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    control = world.resources.control
    real = control.get_history_at
    mutate = history_mutations()[name]

    def mutated(*args: Any, **kwargs: Any) -> Any:
        history = real(*args, **kwargs)
        assert history is not None
        return mutate(history)

    with world.bind() as bound:
        monkeypatch.setattr(control, "get_history_at", pass_first_then(real, mutated))
        with no_runner_io(world, monkeypatch, calls):
            with pytest.raises(FixtureDispatchVisitNotAdmitted):
                await visit(world, bound, admission)
    assert not admission.closed


@pytest.mark.parametrize("kind", ["command_id", "generation"])
async def test_wrong_command_or_generation_history_lookup_is_not_admitted(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    control = world.resources.control
    real = control.get_history_at

    def wrong(revision: int, *, owner_generation: int, command_id: str) -> Any:
        if kind == "command_id":
            return real(revision, owner_generation=owner_generation, command_id="command.nope")
        return real(revision, owner_generation=owner_generation + 1, command_id=command_id)

    with world.bind() as bound:
        monkeypatch.setattr(control, "get_history_at", pass_first_then(real, wrong))
        with no_runner_io(world, monkeypatch, calls):
            with pytest.raises(FixtureDispatchVisitNotAdmitted):
                await visit(world, bound, admission)
    assert not admission.closed


async def test_start_history_is_read_at_the_head_revision_under_the_control_lock(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    control_lock = threading.Lock()
    admission = world.admission(control_lock=control_lock)
    control = world.resources.control
    real = control.get_history_at
    seen: list[tuple[int, int, str, bool]] = []

    def spy(revision: int, *, owner_generation: int, command_id: str) -> Any:
        seen.append((revision, owner_generation, command_id, control_lock.locked()))
        return real(revision, owner_generation=owner_generation, command_id=command_id)

    with world.bind() as bound:
        stop = RegisterCommand(command=command("command.stop", "STOP", 1))
        write(world.writer(), "write.stop.register", stop)
        head = control.get_head()
        assert head.stop_command is None and head.start_command is None
        assert head.revision > world.intent.control_revision
        monkeypatch.setattr(control, "get_history_at", spy)
        result = await visit(world, bound, admission)
    assert result.audit.support == "JOURNAL_CLOSURE"
    assert (head.revision, 1, "command.start", True) in seen
    assert result.observation.observation.control_revision == head.revision


# ---------------------------------------------------------------------------
# Refusals before runner IO
# ---------------------------------------------------------------------------


async def test_used_observation_id_is_refused_before_the_runner(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    with world.bind() as bound:
        first = await visit(world, bound, admission)
        calls = count_fake(monkeypatch)
        monkeypatch.setattr(module, "run_fixture_task", lambda *a, **k: pytest.fail("runner"))
        before = listing(world.task_root)
        with pytest.raises(FixtureDispatchVisitConflict, match="already used"):
            await visit(world, bound, admission)
        assert listing(world.task_root) == before
        assert calls.fake == 0
        retained = world.resources.observations.get_observation("observation.visit1")
        assert retained == first.observation


async def test_prior_owner_original_is_a_conflict_before_the_runner(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    with world.bind() as bound:
        owner2 = next_generation(world)
        admission = FixtureDispatchAdmission(
            world.resources, world.lease, owner2, fixture_test_only=True
        )
        assert admission.check() is not None
        with no_runner_io(world, monkeypatch, calls):
            with pytest.raises(FixtureDispatchVisitConflict, match="does not belong"):
                await visit(world, bound, admission)


@pytest.mark.parametrize("what", ["runtime", "directory"])
async def test_foreign_runtime_and_wrong_directory_are_conflicts_before_the_runner(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    with world.bind() as bound, no_runner_io(world, monkeypatch, calls):
        if what == "runtime":
            monkeypatch.setattr(world.resources, "_runtime_id", "runtime.foreign")
        else:
            monkeypatch.setattr(world.resources, "_state_root", world.root / "elsewhere")
        with pytest.raises(FixtureDispatchVisitConflict, match="does not belong"):
            await visit(world, bound, admission)


async def test_closed_binding_handle_propagates_the_existing_error(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    admission = world.admission()
    with world.bind() as bound:
        pass
    with pytest.raises(FixtureDispatchBindingInvalidInput, match="handle is closed"):
        await visit(world, bound, admission)


# ---------------------------------------------------------------------------
# Cooperative cancellation before and after the mark
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["close", "caller_event"])
async def test_close_or_caller_signal_before_the_final_pre_mark_check_cancels_before_dispatch(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    caller = asyncio.Event()
    probe = Probe(block_call=1)
    monkeypatch.setattr(
        fixture_task_module, "_create_task", probe.wrap(fixture_task_module._create_task)
    )
    with world.bind() as bound:
        keywords: dict[str, Any] = {"cancellation": caller} if source == "caller_event" else {}
        run = asyncio.create_task(visit(world, bound, admission, **keywords))
        assert await asyncio.to_thread(probe.entered.wait, 10)
        if source == "close":
            admission.close()
        else:
            caller.set()
        probe.release.set()
        result = await run
    assert result.runner_observation.status == "CANCELLED_BEFORE_DISPATCH"
    assert result.audit.support == "SCOPED_REVISIONS"
    assert result.audit.claimed_status == "CANCELLED_BEFORE_DISPATCH"
    assert calls.fake == 0
    assert admission.closed is (source == "close")
    assert caller.is_set() is (source == "caller_event")
    head = task_head(world)
    assert head.closure is None and head.task.state == "RUNNING"
    assert invocation(world).phase == "PLANNED"


async def test_closing_between_the_mark_and_execution_start_yields_a_genuine_cancelled_receipt(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    original = SQLiteProviderInvocationStore.mark_dispatched

    def marked(self: SQLiteProviderInvocationStore, key: Any) -> Any:
        result = original(self, key)
        admission.close()
        return result

    monkeypatch.setattr(SQLiteProviderInvocationStore, "mark_dispatched", marked)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert calls.effects == []
    assert result.runner_observation.status == "CLOSED"
    assert result.runner_observation.task_state == "CANCELLED"
    assert result.audit.support == "JOURNAL_CLOSURE"
    record = invocation(world)
    assert record.phase == "RECEIVED" and record.receipt is not None
    outcome = record.receipt.response.exchange.result
    assert outcome.outcome == "CANCELLED"
    assert outcome.started_at is None
    assert outcome.effects == "NONE"


async def test_closing_before_a_later_action_keeps_the_earlier_effect_only(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(spec=spec_with(actions=2))
    calls = count_fake(monkeypatch)
    admission = world.admission()
    counted = FakeProviderAdapter._simulate_effect

    def effect_then_close(self: FakeProviderAdapter, intent: Any) -> None:
        counted(self, intent)
        admission.close()

    monkeypatch.setattr(FakeProviderAdapter, "_simulate_effect", effect_then_close)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert calls.effects == ["action.publish"]
    assert result.audit.support == "JOURNAL_CLOSURE"
    reply = response(world)
    assert reply.exchange.result.outcome == "CANCELLED"
    assert reply.exchange.result.effects == "PARTIAL"
    assert reply.policy_denials == ("POLICY_CANCELLED",)
    assert [item.outcome for item in reply.actions] == ["SUCCEEDED", "CANCELLED"]


@pytest.mark.parametrize("failing_call", [2, 3])
async def test_internal_check_failure_becomes_cancellation_not_a_policy_error(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, failing_call: int
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    real = admission.check
    counter = [0]

    def check() -> Any:
        counter[0] += 1
        if counter[0] == failing_call:
            raise RuntimeError("internal check failure")
        return real()

    monkeypatch.setattr(admission, "check", check)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert result.runner_observation.task_state == "CANCELLED"
    reply = response(world)
    assert reply.exchange.result.outcome == "CANCELLED"
    assert "POLICY_ERROR" not in reply.policy_denials
    assert "POLICY_DENIED" not in reply.policy_denials
    assert (calls.fake, calls.effects) == (1, [])
    if failing_call == 3:
        assert reply.policy_denials == ("POLICY_CANCELLED",)


async def test_authorizer_denies_non_plan_actions_without_touching_latch_or_event(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    admission = world.admission()
    slot = module._Slot()
    slot.event = asyncio.Event()
    actions = tuple(world.spec.invocation_plan.actions)
    authorize = module._fixed_authorizer(actions, admission, slot)
    foreign = actions[0].model_copy(update={"action_id": "action.foreign"})
    changed = actions[0].model_copy(update={"target": "other-target"})
    for intent in (foreign, changed):
        assert (await authorize(intent)).allowed is False
    assert not admission.closed
    assert not slot.event.is_set()
    assert (await authorize(actions[0])).allowed is True
    assert not slot.event.is_set()
    admission.close()
    assert (await authorize(actions[0])).allowed is False
    assert slot.event.is_set()


async def test_authorizer_internal_exception_sets_the_event_and_denies(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    slot = module._Slot()
    slot.event = asyncio.Event()
    actions = tuple(world.spec.invocation_plan.actions)

    def failing() -> Any:
        raise RuntimeError("internal")

    monkeypatch.setattr(admission, "check", failing)
    decision = await module._fixed_authorizer(actions, admission, slot)(actions[0])
    assert decision.allowed is False
    assert slot.event.is_set()


async def test_transient_check_failure_is_rechecked_once_before_cancelling(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    real = admission.check
    counter = [0]

    def flaky() -> Any:
        counter[0] += 1
        return None if counter[0] == 2 else real()

    monkeypatch.setattr(admission, "check", flaky)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert result.runner_observation.task_state == "COMPLETED"
    assert counter[0] == 4
    assert not admission.closed


async def test_persistent_transient_failure_cancels_without_latching(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    real = admission.check
    counter = [0]

    def flaky() -> Any:
        counter[0] += 1
        return None if counter[0] in (2, 3) else real()

    monkeypatch.setattr(admission, "check", flaky)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert result.runner_observation.task_state == "CANCELLED"
    assert not admission.closed


async def test_scenario_reaches_the_visits_own_fake_adapter(
    make_world: Callable[..., World],
) -> None:
    world = make_world()
    admission = world.admission()
    with world.bind() as bound:
        failed = await visit(world, bound, admission, scenario="TRANSIENT_FAILURE")
    assert failed.runner_observation.task_state == "FAILED"
    error = response(world).exchange.result.error
    assert error is not None and error.kind == "TRANSIENT_FAILURE"


async def test_caller_event_cancels_a_running_fake_without_being_mutated(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    gate = asyncio.Event()
    caller = asyncio.Event()
    entered = asyncio.Event()
    original = FakeProviderAdapter.execute

    async def announcing(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        entered.set()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(FakeProviderAdapter, "execute", announcing)
    with world.bind() as bound:
        run = asyncio.create_task(
            visit(world, bound, admission, cancellation=caller, execution_gate=gate)
        )
        await asyncio.wait_for(entered.wait(), timeout=20)
        caller.set()
        result = await run
    assert result.runner_observation.task_state == "CANCELLED"
    outcome = response(world).exchange.result
    assert outcome.outcome == "CANCELLED" and outcome.started_at is not None
    assert outcome.effects == "NONE"
    assert not gate.is_set() and caller.is_set()
    assert not admission.closed


# ---------------------------------------------------------------------------
# Caller cancellation: complete drain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cancels", [1, 3])
async def test_cancellation_during_a_blocked_boundary_one_check_drains_completely(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, cancels: int
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    probe = Probe(block_call=1)
    monkeypatch.setattr(admission, "check", probe.wrap(admission.check))
    with world.bind() as bound:
        run = asyncio.create_task(visit(world, bound, admission))
        await cancel_while_blocked(run, probe, cancels=cancels)
        bound.validate()
        world.lease.validate()
    assert not admission.closed
    assert stored_claim(world).status == "CANCELLED_BEFORE_DISPATCH"
    assert calls.fake == 0
    assert task_head(world).closure is None


@pytest.mark.parametrize("cancels", [1, 3])
async def test_cancellation_during_a_blocked_boundary_three_check_drains_completely(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, cancels: int
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    probe = Probe(block_call=3)
    monkeypatch.setattr(admission, "check", probe.wrap(admission.check))
    with world.bind() as bound:
        run = asyncio.create_task(visit(world, bound, admission))
        assert await asyncio.to_thread(probe.entered.wait, 10)
        for _ in range(cancels):
            run.cancel()
            await asyncio.sleep(0)
        assert not run.done()
        assert not probe.finished.is_set()
        rival = await run_fixture_task(
            world.spec, world.task_root, ForbiddenAdapter(), fixture_test_only=True
        )
        assert rival.status == "BUSY"
        probe.release.set()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert probe.drained()
        bound.validate()
    assert not admission.closed
    claim = stored_claim(world)
    assert (claim.status, claim.task_state) == ("CLOSED", "CANCELLED")
    assert response(world).policy_denials == ("POLICY_CANCELLED",)
    assert (calls.fake, calls.effects) == (1, [])


async def test_fake_deadline_during_a_blocked_boundary_three_check_waits_for_the_thread(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(spec=spec_with(timeout=1))
    admission = world.admission()
    probe = Probe(block_call=3)
    monkeypatch.setattr(admission, "check", probe.wrap(admission.check))
    with world.bind() as bound:
        run = asyncio.create_task(visit(world, bound, admission))
        assert await asyncio.to_thread(probe.entered.wait, 10)
        asyncio.get_running_loop().call_later(1.6, probe.release.set)
        result = await run
        assert probe.drained()
    assert result.runner_observation.task_state == "FAILED"
    error = response(world).exchange.result.error
    assert error is not None and error.kind == "TIMEOUT"
    assert not admission.closed


@pytest.mark.parametrize("target", ["register", "open", "audit"])
@pytest.mark.parametrize("cancels", [1, 3])
async def test_cancellation_during_registration_handle_and_audit_calls_drains_completely(
    make_world: Callable[..., World],
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    cancels: int,
) -> None:
    world = make_world()
    admission = world.admission()
    probe = Probe(block_call=1)
    if target == "register":
        observations = world.resources.observations
        monkeypatch.setattr(observations, "register", probe.wrap(observations.register))
    elif target == "open":
        opener = getattr(module, "open_existing_fixture_task_resources")
        monkeypatch.setattr(module, "open_existing_fixture_task_resources", probe.wrap(opener))
    else:
        audit = getattr(module, "audit_fixture_dispatch_observation")
        monkeypatch.setattr(module, "audit_fixture_dispatch_observation", probe.wrap(audit))
    with world.bind() as bound:
        run = asyncio.create_task(visit(world, bound, admission))
        await cancel_while_blocked(run, probe, cancels=cancels)
        bound.validate()
    assert not admission.closed
    claim = stored_claim(world)
    assert claim.status == "CLOSED" and claim.task_state == "COMPLETED"
    assert task_head(world).closure is not None


# ---------------------------------------------------------------------------
# Runner outcomes, reconciliation and retries
# ---------------------------------------------------------------------------


async def test_rival_runner_lock_holder_yields_a_busy_observation_with_caller_only_support(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    with world.bind() as bound:
        with _root_lock(world.task_root, RUNNER_LOCK):
            result = await visit(world, bound, admission)
    assert result.runner_observation.status == "BUSY"
    assert result.audit.claimed_status == "BUSY"
    assert result.audit.support == "CALLER_REPORT_ONLY"
    assert stored_claim(world).status == "BUSY"
    assert calls.fake == 0


async def test_dispatched_without_receipt_is_reconciled_not_called_again(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    calls = count_fake(monkeypatch)
    caller = asyncio.Event()
    caller.set()
    with world.bind() as bound:
        first = await visit(world, bound, admission, cancellation=caller)
        assert first.runner_observation.status == "CANCELLED_BEFORE_DISPATCH"
        # A previous owner marked the invocation and died before recording a receipt.
        task_stores(world)["driver"].invocation_store.mark_dispatched(
            world.spec.invocation_plan.key
        )
        record = invocation(world)
        assert (record.phase, record.receipt) == ("DISPATCHED", None)
        result = await visit(world, bound, admission, "observation.visit2")
    assert calls.fake == 0
    assert result.runner_observation.status == "WAITING_RECONCILIATION"
    assert result.audit.support == "SCOPED_REVISIONS"
    assert result.audit.claimed_status == "WAITING_RECONCILIATION"
    assert invocation(world).phase == "DISPATCHED"


async def test_unknown_outcome_receipt_waits_and_is_never_dispatched_twice(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    calls = count_fake(monkeypatch)
    with world.bind() as bound:
        first = await visit(world, bound, admission, scenario="UNKNOWN_OUTCOME")
        second = await visit(world, bound, admission, "observation.visit2")
    assert first.runner_observation.status == "WAITING_RECONCILIATION"
    assert second.runner_observation.status == "WAITING_RECONCILIATION"
    assert second.audit.support == "SCOPED_REVISIONS"
    assert calls.fake == 1


async def test_registration_failure_is_recovered_by_a_new_binding_without_a_second_call(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    observations = world.resources.observations
    real = observations.register

    def failing(observation: Any) -> Any:
        raise StorageUnavailable("registration unavailable")

    with world.bind() as bound:
        monkeypatch.setattr(observations, "register", failing)
        with pytest.raises(StorageUnavailable, match="registration unavailable"):
            await visit(world, bound, admission)
    assert calls.fake == 1
    assert observations.get_observation("observation.visit1") is None
    task_revision = task_head(world).storage_revision
    run_revision = run_head(world).storage_revision
    monkeypatch.setattr(observations, "register", real)
    with world.bind() as rebound:
        result = await visit(world, rebound, admission, "observation.visit2")
    assert calls.fake == 1
    assert task_head(world).storage_revision == task_revision
    assert run_head(world).storage_revision == run_revision
    assert result.runner_observation.status == "CLOSED"
    assert result.audit.support == "JOURNAL_CLOSURE"


async def test_registration_conflict_propagates_unchanged_after_drain(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()

    def conflicting(observation: Any) -> Any:
        raise DispatchObservationConflict("observation conflict")

    monkeypatch.setattr(world.resources.observations, "register", conflicting)
    with world.bind() as bound:
        with pytest.raises(DispatchObservationConflict):
            await visit(world, bound, admission)
        bound.validate()


# ---------------------------------------------------------------------------
# Authority: no locks, no graph or provider calls in the audit
# ---------------------------------------------------------------------------


def test_module_source_acquires_no_lock_and_imports_no_lock_primitive() -> None:
    tree = ast.parse(Path(module.__file__).read_text(encoding="ascii"))
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert "fcntl" not in imported and "_root_lock" not in imported
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not attributes & {"acquire", "flock", "lockf", "release"}


async def test_visit_takes_no_lock_of_its_own(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    acquisitions = [0]
    original_acquire = LocalOwnerLock.acquire

    def counted(self: LocalOwnerLock) -> LocalOwnerLock:
        acquisitions[0] += 1
        return original_acquire(self)

    traced: list[tuple[str, int]] = []
    real_flock = fcntl.flock

    def flock(descriptor: int, operation: int) -> None:
        traced.append((os.readlink(f"/proc/self/fd/{descriptor}"), operation))
        real_flock(descriptor, operation)

    with world.bind() as bound:
        monkeypatch.setattr(LocalOwnerLock, "acquire", counted)
        monkeypatch.setattr(fcntl, "flock", flock)
        await visit(world, bound, admission)
        monkeypatch.setattr(fcntl, "flock", real_flock)
    assert acquisitions == [0]
    root_lock = str(world.root / "runtime-owner.lock")
    revalidate = {fcntl.LOCK_EX | fcntl.LOCK_NB}
    held_and_released = {fcntl.LOCK_EX | fcntl.LOCK_NB, fcntl.LOCK_UN}
    allowed = {
        root_lock: revalidate,
        str(world.task_root / "runtime-owner.lock"): revalidate,
        str(world.task_root / RUNNER_LOCK): held_and_released,
        str(world.task_root / BRIDGE_LOCK): held_and_released,
    }
    assert traced
    for path, operation in traced:
        assert operation in allowed.get(path, set()), (path, operation)
    assert any(path == root_lock for path, _ in traced)


async def test_audit_makes_no_provider_or_graph_call(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    drivers = [0]
    original_init = OfflineRunDriver.__init__

    def counting_init(self: OfflineRunDriver, *args: Any, **kwargs: Any) -> None:
        drivers[0] += 1
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(OfflineRunDriver, "__init__", counting_init)
    real_audit = getattr(module, "audit_fixture_dispatch_observation")
    before: list[Any] = []
    after: list[Any] = []

    def graph_files() -> dict[str, bytes]:
        names = ("graph.sqlite", "task_graph.sqlite")
        return {name: (world.task_root / name).read_bytes() for name in names}

    def audited(*args: Any, **kwargs: Any) -> Any:
        before.append((calls.fake, drivers[0], graph_files()))
        result = real_audit(*args, **kwargs)
        after.append((calls.fake, drivers[0], graph_files()))
        return result

    monkeypatch.setattr(module, "audit_fixture_dispatch_observation", audited)
    with world.bind() as bound:
        result = await visit(world, bound, admission)
    assert result.audit.support == "JOURNAL_CLOSURE"
    assert before and before == after
    assert calls.fake == 1


# ---------------------------------------------------------------------------
# User cancellation: delivered only at the adapter boundary
# ---------------------------------------------------------------------------


async def test_user_cancellation_known_at_start_marks_dispatched_then_cancels_pre_start(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    user = asyncio.Event()
    user.set()
    marks: list[Any] = []
    original = SQLiteProviderInvocationStore.mark_dispatched

    def marked(self: SQLiteProviderInvocationStore, key: Any) -> Any:
        marks.append(key)
        return original(self, key)

    monkeypatch.setattr(SQLiteProviderInvocationStore, "mark_dispatched", marked)
    with world.bind() as bound:
        result = await visit(world, bound, admission, user_cancellation=user)
    assert len(marks) == 1
    assert result.runner_observation.status == "CLOSED"
    assert result.runner_observation.task_state == "CANCELLED"
    assert result.audit.support == "JOURNAL_CLOSURE"
    assert (calls.fake, calls.effects) == (1, [])
    outcome = response(world).exchange.result
    assert outcome.outcome == "CANCELLED"
    assert outcome.started_at is None
    assert outcome.effects == "NONE"
    head = task_head(world)
    assert head.closure is not None and head.closure.run_state == "CANCELLED"
    assert not admission.closed


async def test_user_cancellation_during_the_gate_yields_a_started_cancelled_receipt(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    gate = asyncio.Event()
    user = asyncio.Event()
    entered = asyncio.Event()
    original = FakeProviderAdapter.execute

    async def announcing(self: FakeProviderAdapter, *args: Any, **kwargs: Any) -> Any:
        entered.set()
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(FakeProviderAdapter, "execute", announcing)
    with world.bind() as bound:
        run = asyncio.create_task(
            visit(world, bound, admission, user_cancellation=user, execution_gate=gate)
        )
        await asyncio.wait_for(entered.wait(), timeout=20)
        assert not run.done()
        user.set()
        result = await run
    assert result.runner_observation.task_state == "CANCELLED"
    assert result.audit.support == "JOURNAL_CLOSURE"
    outcome = response(world).exchange.result
    assert outcome.outcome == "CANCELLED" and outcome.started_at is not None
    assert outcome.effects == "NONE"
    assert not gate.is_set() and user.is_set()
    assert not admission.closed


async def test_user_cancellation_never_reaches_the_graph_pre_mark_checks(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    user = asyncio.Event()
    probe = Probe(block_call=1)
    monkeypatch.setattr(
        fixture_task_module, "_create_task", probe.wrap(fixture_task_module._create_task)
    )
    with world.bind() as bound:
        run = asyncio.create_task(visit(world, bound, admission, user_cancellation=user))
        assert await asyncio.to_thread(probe.entered.wait, 10)
        user.set()
        probe.release.set()
        result = await run
    # Unlike the private and caller signals, the user signal does not end the visit before the
    # dispatch mark: the adapter still returns its own CANCELLED receipt.
    assert result.runner_observation.status == "CLOSED"
    assert result.runner_observation.task_state == "CANCELLED"
    assert calls.fake == 1
    assert invocation(world).phase == "RECEIVED"
    assert task_head(world).closure is not None


async def test_user_cancellation_after_the_receipt_leaves_the_task_completed(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world()
    admission = world.admission()
    user = asyncio.Event()
    loop = asyncio.get_running_loop()
    original = SQLiteProviderInvocationStore.record_response

    def after_receipt(self: SQLiteProviderInvocationStore, *args: Any, **kwargs: Any) -> Any:
        result = original(self, *args, **kwargs)
        loop.call_soon_threadsafe(user.set)
        return result

    monkeypatch.setattr(SQLiteProviderInvocationStore, "record_response", after_receipt)
    with world.bind() as bound:
        result = await visit(world, bound, admission, user_cancellation=user)
    assert result.runner_observation.task_state == "COMPLETED"
    assert result.audit.support == "JOURNAL_CLOSURE"
    assert response(world).exchange.result.outcome == "SUCCEEDED"
    assert user.is_set()


@pytest.mark.parametrize("value", [threading.Event(), object(), True])
async def test_user_cancellation_must_be_an_asyncio_event_or_none(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, value: Any
) -> None:
    world = make_world()
    calls = count_fake(monkeypatch)
    admission = world.admission()
    with no_runner_io(world, monkeypatch, calls), world.bind() as bound:
        with pytest.raises(FixtureDispatchVisitInvalidInput):
            await visit(world, bound, admission, user_cancellation=value)
