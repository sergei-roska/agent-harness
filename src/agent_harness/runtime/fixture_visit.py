"""One owned fixture visit of a bound original under a live Runtime admission latch."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.configuration import ConfigurationSnapshot
from agent_harness.contracts.execution import ActionIntent, AttemptRecord
from agent_harness.contracts.providers import CapabilitySet, ProviderExecutionRequest
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.control_plane.fixture_dispatch_binding import BoundFixtureDispatchIntent
from agent_harness.control_plane.fixture_observation_audit import (
    FixtureObservationAudit,
    audit_fixture_dispatch_observation,
)
from agent_harness.core import FixtureTaskObservation, run_fixture_task
from agent_harness.core.fixture_scenario import (
    FIXTURE_ACTION_DENIED_REASON,
    is_fixture_action_allowed,
)
from agent_harness.providers.base import (
    ActionAuthorizer,
    ActionPolicyDecision,
    ProviderAdapterResult,
)
from agent_harness.providers.fake import FakeProviderAdapter, FakeScenario
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalOwnerLockContended,
    LocalOwnerPathError,
)
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureRunnerObservationClaim,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.runtime_control_history import RuntimeControlHistoryObservation

_OBSERVATION_ID = TypeAdapter(OpaqueId)
_LOCK_TYPE = type(threading.Lock())
_SCENARIOS = frozenset(
    {
        "SUCCESS",
        "AUTHENTICATION",
        "VERIFIED_QUOTA",
        "TRANSIENT_FAILURE",
        "TIMEOUT",
        "CANCELLATION",
        "UNKNOWN_OUTCOME",
    }
)
_DENIED_REASON = "action is not part of the pinned invocation plan"
_ADMITTED_REASON = "fixture Runtime admission is open"
_DENIED_ADMISSION_REASON = "fixture Runtime admission is closed"


class FixtureDispatchVisitError(Exception):
    """Base error for the owned fixture visit."""


class FixtureDispatchVisitInvalidInput(FixtureDispatchVisitError):
    """A flag, type, identifier, scenario or admission pairing is invalid."""


class FixtureDispatchVisitNotAdmitted(FixtureDispatchVisitError):
    """Live Runtime admission was not open at visit start."""


class FixtureDispatchVisitConflict(FixtureDispatchVisitError):
    """The bound original, Runtime, owner or observation identity does not fit this visit."""


@dataclass(frozen=True)
class FixtureDispatchVisit:
    """In-process result of one visit; never a contract, Task decision or settlement."""

    runner_observation: FixtureTaskObservation
    observation: StoredFixtureDispatchObservation
    audit: FixtureObservationAudit


def _require_flag(value: object) -> None:
    if type(value) is not bool or value is not True:
        raise FixtureDispatchVisitInvalidInput("fixture_test_only must be true")


class FixtureDispatchAdmission:
    """Trusted in-process one-way latch plus live Runtime admission check."""

    def __init__(
        self,
        resources: FixtureRuntimeResources,
        lease: LocalOwnerLock,
        owner: RuntimeOwnerIdentity,
        *,
        control_lock: threading.Lock | None = None,
        fixture_test_only: bool = False,
    ) -> None:
        _require_flag(fixture_test_only)
        if type(resources) is not FixtureRuntimeResources:
            raise FixtureDispatchVisitInvalidInput("resources handle is invalid")
        if type(lease) is not LocalOwnerLock:
            raise FixtureDispatchVisitInvalidInput("Runtime lease is invalid")
        if type(owner) is not RuntimeOwnerIdentity:
            raise FixtureDispatchVisitInvalidInput("owner identity is invalid")
        if control_lock is not None and type(control_lock) is not _LOCK_TYPE:
            raise FixtureDispatchVisitInvalidInput("control_lock must be a threading.Lock")
        if resources.control.mode != "FIXTURE_DISPATCH":
            raise FixtureDispatchVisitInvalidInput("resources handle is not fixture dispatch")
        if owner.runtime_id != resources.runtime_id:
            raise FixtureDispatchVisitInvalidInput("owner identity does not match the Runtime")
        self._resources = resources
        self._lease = lease
        self._owner = owner
        self._control_lock = control_lock
        self._lock = threading.Lock()
        self._closed = False
        self._registered: list[tuple[asyncio.Event, asyncio.AbstractEventLoop]] = []

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    @property
    def owner(self) -> RuntimeOwnerIdentity:
        return self._owner

    def close(self) -> None:
        """Latch closed and wake every active visit; idempotent and thread-safe."""
        with self._lock:
            self._closed = True
            registered = tuple(self._registered)
        for event, loop in registered:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                continue

    def check(self) -> RuntimeControlHead | None:
        """Return the live head while admission holds; never raises."""
        try:
            return self._check()
        except Exception:
            return None

    def _check(self) -> RuntimeControlHead | None:
        if self.closed:
            return None
        try:
            self._lease.validate()
        except (LocalOwnerPathError, LocalOwnerLockContended):
            self.close()
            return None
        with self._control_guard():
            self._resources.validate()
            head = self._resources.control.get_head()
        if not self._head_admits(head):
            self.close()
            return None
        return head

    def _control_guard(self) -> AbstractContextManager[object]:
        return nullcontext() if self._control_lock is None else self._control_lock

    def _head_admits(self, head: RuntimeControlHead) -> bool:
        owner = head.owner
        if head.recovery_only or head.stop_command is not None:
            return False
        return owner is not None and owner.identity == self._owner and owner.state == "RUNNING"

    def start_history_admits(self, head: RuntimeControlHead, start_command_id: str) -> bool:
        """Boundary 1 only: the audit's observer predicate on immutable START history."""
        try:
            with self._control_guard():
                history = self._resources.control.get_history_at(
                    head.revision,
                    owner_generation=self._owner.generation,
                    command_id=start_command_id,
                )
            if not isinstance(history, RuntimeControlHistoryObservation):
                return False
            owner = history.owner
            command = history.command
            if owner is None or command is None:
                return False
            record = command.record
            return (
                history.runtime_id == self._owner.runtime_id
                and history.revision == head.revision
                and history.owner_generation == self._owner.generation
                and history.command_id == start_command_id
                and owner.record.identity == self._owner
                and owner.record.state
                in {"RUNNING", "STOPPING", "RECOVERY_REQUIRED", "STOPPED", "FAILED"}
                and record.command.command_id == start_command_id
                and record.command.runtime_id == self._owner.runtime_id
                and record.command.operation == "START"
                and record.command.target_generation + 1 == self._owner.generation
                and record.outcome == "SUCCEEDED"
                and record.runtime_state == "RUNNING"
                and record.acknowledged_by == self._owner
            )
        except Exception:
            return False

    def _register(self, event: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            if self._closed:
                event.set()
            self._registered.append((event, loop))

    def _deregister(self, event: asyncio.Event) -> None:
        with self._lock:
            self._registered = [item for item in self._registered if item[0] is not event]


async def _drain(task: asyncio.Task[Any]) -> None:
    """Await an owned task to completion, absorbing repeated cancellation."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break
    if task.done() and not task.cancelled():
        try:
            task.exception()
        except asyncio.CancelledError:
            pass


async def _relay(source: asyncio.Event, target: asyncio.Event) -> None:
    await source.wait()
    target.set()


async def _offload[T](function: Callable[[], T]) -> T:
    """Run one blocking call in the default executor and never abandon its future."""
    future = asyncio.get_running_loop().run_in_executor(None, function)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        if future.done() and not future.cancelled():
            future.exception()
        raise


async def _admitted(admission: FixtureDispatchAdmission) -> RuntimeControlHead | None:
    """Boundaries 2 and 3: one immediate re-check of a None that did not latch."""
    head = await _offload(admission.check)
    if head is None and not admission.closed:
        head = await _offload(admission.check)
    return head


class _Slot:
    """Per-visit holder of the current combined cancellation event."""

    event: asyncio.Event | None = None


class _FixedAdapter:
    """Fixed wrapper that checks admission before delegating to the fake adapter."""

    def __init__(
        self,
        fake: FakeProviderAdapter,
        admission: FixtureDispatchAdmission,
        private: asyncio.Event,
        slot: _Slot,
        user_cancellation: asyncio.Event | None = None,
    ) -> None:
        self._fake = fake
        self._admission = admission
        self._private = private
        self._slot = slot
        self._user_cancellation = user_cancellation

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
        authorizer: ActionAuthorizer | None = None,
        actions: tuple[ActionIntent, ...] = (),
    ) -> ProviderAdapterResult:
        combined = asyncio.Event()
        self._slot.event = combined
        relays: list[asyncio.Task[None]] = []
        try:
            try:
                for source in (cancellation, self._private, self._user_cancellation):
                    if source is None:
                        continue
                    if source.is_set():
                        combined.set()
                    else:
                        relays.append(asyncio.create_task(_relay(source, combined)))
                if await _admitted(self._admission) is None:
                    combined.set()
            except Exception:
                combined.set()
            return await self._fake.execute(
                request,
                snapshot,
                attempt,
                cancellation=combined,
                authorizer=authorizer,
                actions=actions,
            )
        finally:
            for relay in relays:
                relay.cancel()
            for relay in relays:
                await _drain(relay)


def _fixed_authorizer(
    plan_actions: tuple[ActionIntent, ...],
    admission: FixtureDispatchAdmission,
    slot: _Slot,
) -> ActionAuthorizer:
    plan_policy = tuple(
        is_fixture_action_allowed(action.operation, action.target, fixture_test_only=True)
        for action in plan_actions
    )

    async def authorize(intent: ActionIntent) -> ActionPolicyDecision:
        if not any(intent == action for action in plan_actions):
            return ActionPolicyDecision(allowed=False, reason=_DENIED_REASON)
        if not is_fixture_action_allowed(
            intent.operation, intent.target, fixture_test_only=True
        ) or not all(plan_policy):
            return ActionPolicyDecision(allowed=False, reason=FIXTURE_ACTION_DENIED_REASON)
        try:
            admitted = await _admitted(admission) is not None
        except Exception:
            admitted = False
        if admitted:
            return ActionPolicyDecision(allowed=True, reason=_ADMITTED_REASON)
        event = slot.event
        if event is not None:
            event.set()
        return ActionPolicyDecision(allowed=False, reason=_DENIED_ADMISSION_REASON)

    return authorize


async def visit_bound_fixture_dispatch(
    bound: BoundFixtureDispatchIntent,
    observation_id: str,
    *,
    resources: FixtureRuntimeResources,
    admission: FixtureDispatchAdmission,
    cancellation: asyncio.Event | None = None,
    scenario: FakeScenario = "SUCCESS",
    execution_gate: asyncio.Event | None = None,
    user_cancellation: asyncio.Event | None = None,
    fixture_test_only: bool = False,
) -> FixtureDispatchVisit:
    """Run one bound original through the fixture runner, then register and audit it."""
    _require_flag(fixture_test_only)
    if type(bound) is not BoundFixtureDispatchIntent:
        raise FixtureDispatchVisitInvalidInput("bound intent is invalid")
    if type(resources) is not FixtureRuntimeResources:
        raise FixtureDispatchVisitInvalidInput("resources handle is invalid")
    if type(admission) is not FixtureDispatchAdmission:
        raise FixtureDispatchVisitInvalidInput("admission is invalid")
    try:
        _OBSERVATION_ID.validate_python(observation_id, strict=True)
    except (ValidationError, ValueError, TypeError) as error:
        raise FixtureDispatchVisitInvalidInput("observation_id is invalid") from error
    if not isinstance(scenario, str) or scenario not in _SCENARIOS:
        raise FixtureDispatchVisitInvalidInput("scenario is unsupported")
    if cancellation is not None and not isinstance(cancellation, asyncio.Event):
        raise FixtureDispatchVisitInvalidInput("cancellation must be an asyncio.Event or None")
    if execution_gate is not None and not isinstance(execution_gate, asyncio.Event):
        raise FixtureDispatchVisitInvalidInput("execution_gate must be an asyncio.Event or None")
    if user_cancellation is not None and not isinstance(user_cancellation, asyncio.Event):
        raise FixtureDispatchVisitInvalidInput("user_cancellation must be an asyncio.Event or None")
    if admission._resources is not resources:
        raise FixtureDispatchVisitInvalidInput("admission does not belong to these resources")

    private = asyncio.Event()
    worker = asyncio.create_task(
        _visit(
            bound,
            observation_id,
            resources,
            admission,
            cancellation,
            scenario,
            execution_gate,
            private,
            user_cancellation,
        )
    )
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        private.set()
        await _drain(worker)
        raise


async def _visit(
    bound: BoundFixtureDispatchIntent,
    observation_id: str,
    resources: FixtureRuntimeResources,
    admission: FixtureDispatchAdmission,
    cancellation: asyncio.Event | None,
    scenario: FakeScenario,
    execution_gate: asyncio.Event | None,
    private: asyncio.Event,
    user_cancellation: asyncio.Event | None,
) -> FixtureDispatchVisit:
    monitor: asyncio.Task[None] | None = None
    registered = False
    try:
        admission._register(private, asyncio.get_running_loop())
        registered = True
        if cancellation is not None:
            if cancellation.is_set():
                private.set()
            else:
                monitor = asyncio.create_task(_relay(cancellation, private))
        return await _visit_registered(
            bound,
            observation_id,
            resources,
            admission,
            scenario,
            execution_gate,
            private,
            user_cancellation,
        )
    finally:
        if monitor is not None:
            monitor.cancel()
            await _drain(monitor)
        if registered:
            admission._deregister(private)


async def _visit_registered(
    bound: BoundFixtureDispatchIntent,
    observation_id: str,
    resources: FixtureRuntimeResources,
    admission: FixtureDispatchAdmission,
    scenario: FakeScenario,
    execution_gate: asyncio.Event | None,
    private: asyncio.Event,
    user_cancellation: asyncio.Event | None,
) -> FixtureDispatchVisit:
    await _offload(bound.validate)
    original = bound.original
    preparation = bound.preparation
    if (
        original.receipt.runtime_id != resources.runtime_id
        or original.intent.owner_identity != admission.owner
        or preparation.state_directory != resources.state_root / original.intent.relative_task_root
    ):
        raise FixtureDispatchVisitConflict("bound original does not belong to this visit")
    if await _offload(lambda: resources.observations.get_observation(observation_id)) is not None:
        raise FixtureDispatchVisitConflict("observation_id is already used")
    head = await _offload(admission.check)
    start_command_id = original.intent.start_command_id
    if head is None or not await _offload(
        lambda: admission.start_history_admits(head, start_command_id)
    ):
        raise FixtureDispatchVisitNotAdmitted("Runtime admission is not open")
    control_revision = head.revision

    spec = preparation.spec
    slot = _Slot()
    adapter = _FixedAdapter(
        FakeProviderAdapter(
            fixture_test_only=True, scenario=scenario, execution_gate=execution_gate
        ),
        admission,
        private,
        slot,
        user_cancellation,
    )
    runner_observation = await run_fixture_task(
        spec,
        preparation.state_directory,
        adapter,
        authorizer=_fixed_authorizer(tuple(spec.invocation_plan.actions), admission, slot),
        cancellation=private,
        fixture_test_only=True,
    )

    await _offload(bound.validate)
    await _offload(resources.validate)
    await _offload(admission._lease.validate)
    observation = FixtureDispatchObservation(
        test_only=True,
        observation_id=observation_id,
        original=original,
        observer_identity=admission.owner,
        control_revision=control_revision,
        start_command_id=start_command_id,
        observed_at=datetime.now(UTC),
        runner_observation=FixtureRunnerObservationClaim.model_validate_json(
            runner_observation.model_dump_json()
        ),
    )
    stored = await _offload(lambda: resources.observations.register(observation))

    if runner_observation.status == "BUSY":
        audit = await _offload(
            lambda: audit_fixture_dispatch_observation(
                bound,
                observation_id,
                observations=resources.observations,
                control=resources.control,
                fixture_test_only=True,
            )
        )
    else:
        task_resources = await _offload(
            lambda: open_existing_fixture_task_resources(preparation, fixture_test_only=True)
        )
        audit = await _offload(
            lambda: audit_fixture_dispatch_observation(
                bound,
                observation_id,
                observations=resources.observations,
                control=resources.control,
                tasks=task_resources.tasks,
                runs=task_resources.runs,
                invocations=task_resources.invocations,
                fixture_test_only=True,
            )
        )
        await _offload(task_resources.validate)

    await _offload(bound.validate)
    return FixtureDispatchVisit(
        runner_observation=runner_observation, observation=stored, audit=audit
    )


__all__ = [
    "FixtureDispatchAdmission",
    "FixtureDispatchVisit",
    "FixtureDispatchVisitConflict",
    "FixtureDispatchVisitError",
    "FixtureDispatchVisitInvalidInput",
    "FixtureDispatchVisitNotAdmitted",
    "visit_bound_fixture_dispatch",
]
