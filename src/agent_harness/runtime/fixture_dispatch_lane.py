"""One dispatch lane for the installed fixture owner: discovery, retry ledger, one worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.control_plane.fixture_dispatch_binding import BoundFixtureDispatchIntent
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixturePreparationResult,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.core.fixture_scenario import FIXTURE_HOLD_SECONDS, FixtureScenario
from agent_harness.providers.fake import FakeScenario
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources
from agent_harness.runtime.fixture_visit import (
    FixtureDispatchAdmission,
    FixtureDispatchVisit,
    FixtureDispatchVisitNotAdmitted,
    visit_bound_fixture_dispatch,
)
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.dispatch import (
    DispatchIntentStoreFull,
    FixtureDispatchIntent,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.dispatch_observations import DispatchObservationStoreFull
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.submissions import FixtureSubmissionCursor

_SCAN_INTERVAL = 1.0
_RETRY_DELAY = 1.0
_COUNTED_LIMIT = 5
_PAGE_LIMIT = 16
_PAGE_SIZE = 64
_ID_INCREASES = 64
_JOIN_POLL = 0.05
_WORKER_NAME = "fixture-dispatch-lane"
_EXECUTOR_PREFIX = "fixture-dispatch-lane-exec"
_INTENT_ENCODING = "agent-harness-fixture-intent-id-v1"
_OBSERVATION_ENCODING = "agent-harness-fixture-observation-id-v1"

LedgerState = Literal["ACTIVE", "RESOLVED", "PARKED"]
OutcomeKind = Literal["RESOLVED", "PARKED", "COUNTED", "UNCOUNTED"]


@dataclass(frozen=True)
class FixtureDispatchLaneSeam:
    """Private test seam: the fixed fake scenario and an optional execution gate."""

    scenario: FakeScenario | None = None
    execution_gate: asyncio.Event | None = None


@dataclass(frozen=True)
class LaneOutcome:
    """Sanitized result of one worker attempt; never a Task decision."""

    kind: OutcomeKind
    detail: str
    registered_intent: bool = False
    registered_observation: bool = False


@dataclass
class LedgerEntry:
    state: LedgerState = "ACTIVE"
    counted: int = 0
    due: float = 0.0
    attempts: int = 0
    foreign: bool = False
    last: LaneOutcome | None = None


class _UserCancel:
    """Thread-safe latch from the owner thread into one visit's user-cancellation event."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._latched = False
        self._event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def latched(self) -> bool:
        with self._lock:
            return self._latched

    def latch(self) -> None:
        """Remember a durable request and wake the registered visit event, if any."""
        with self._lock:
            self._latched = True
            event, loop = self._event, self._loop
            if event is None or loop is None:
                return
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                return

    def register(self, event: asyncio.Event, loop: asyncio.AbstractEventLoop) -> None:
        """Bind the visit event from the visit loop thread; a latched request is applied now."""
        with self._lock:
            self._event, self._loop = event, loop
            if self._latched:
                event.set()

    def deregister(self) -> None:
        with self._lock:
            self._event = None
            self._loop = None


@dataclass
class _Job:
    submission_id: str
    original: StoredFixtureDispatchIntent | None
    intent: FixtureDispatchIntent | None = None
    observation_id: str | None = None
    outcome: LaneOutcome | None = None
    cancel: _UserCancel = field(default_factory=_UserCancel)


class _LaneError(Exception):
    """Internal classification error for the worker."""


class _IdExhausted(_LaneError):
    """Every candidate observation ID in the bounded range is already used."""


class _Mismatch(_LaneError):
    """The preparation result does not agree with the prepared spec."""


def _id_digest(payload: Mapping[str, object]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()[:40]


def intent_id_for(runtime_id: str, generation: int, submission_id: str) -> str:
    """Return the deterministic minted intent ID for one submission in one generation."""
    digest = _id_digest(
        {
            "encoding": _INTENT_ENCODING,
            "generation": generation,
            "runtime_id": runtime_id,
            "submission_id": submission_id,
        }
    )
    return f"intent-{digest}"


def observation_id_for(generation: int, intent_id: str, attempt: int) -> str:
    """Return the deterministic observation ID for one attempt number of an intent."""
    digest = _id_digest(
        {
            "attempt": attempt,
            "encoding": _OBSERVATION_ENCODING,
            "generation": generation,
            "intent_id": intent_id,
        }
    )
    return f"obs-{digest}"


class FixtureDispatchLane:
    """At most one dispatch worker thread plus the in-memory discovery ledger."""

    def __init__(
        self,
        resources: FixtureRuntimeResources,
        lease: LocalOwnerLock,
        identity: RuntimeOwnerIdentity,
        start_command_id: str,
        control_lock: threading.Lock,
        *,
        seam: FixtureDispatchLaneSeam | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._resources = resources
        self._identity = identity
        self._start_command_id = start_command_id
        self._seam = FixtureDispatchLaneSeam() if seam is None else seam
        self._clock = clock
        self._admission = FixtureDispatchAdmission(
            resources, lease, identity, control_lock=control_lock, fixture_test_only=True
        )
        self._ledger: dict[str, LedgerEntry] = {}
        self._worker: threading.Thread | None = None
        self._job: _Job | None = None
        self._last_scan: float | None = None
        self._last_poll: float | None = None
        self._failure: str | None = None

    @property
    def admission(self) -> FixtureDispatchAdmission:
        return self._admission

    @property
    def failure(self) -> str | None:
        """The class name of the first recorded unexpected lane error, if any."""
        return self._failure

    @property
    def worker_alive(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive()

    @property
    def ledger(self) -> Mapping[str, LedgerEntry]:
        return dict(self._ledger)

    def step(self) -> None:
        """One non-blocking lane step; never raises into the owner loop."""
        try:
            self._step()
        except Exception as error:
            self._record_failure(error)

    def drain(self) -> None:
        """Close admission and join the worker with no deadline; never raises."""
        self._admission.close()
        worker = self._worker
        if worker is None:
            return
        while worker.is_alive():
            worker.join(_JOIN_POLL)
        try:
            self._collect(worker)
        except Exception as error:
            self._record_failure(error)

    def _record_failure(self, error: BaseException | str) -> None:
        if self._failure is None:
            self._failure = error if isinstance(error, str) else type(error).__name__
        self._admission.close()

    def _step(self) -> None:
        worker = self._worker
        if worker is not None:
            if worker.is_alive():
                self._poll_active()
                return
            self._collect(worker)
        if self._failure is not None or self._admission.closed:
            return
        now = self._clock()
        if self._last_scan is not None and now - self._last_scan < _SCAN_INTERVAL:
            return
        self._last_scan = now
        job = self._scan(now)
        if job is not None:
            self._start(job)

    def _poll_active(self) -> None:
        """Latch a durable cancellation request on the active job, at most once per interval."""
        job = self._job
        if job is None or job.cancel.latched:
            return
        now = self._clock()
        if self._last_poll is not None and now - self._last_poll < _SCAN_INTERVAL:
            return
        self._last_poll = now
        self._poll_cancellation(job)

    def _poll_cancellation(self, job: _Job) -> None:
        """Read the store for the job; any error is not cancellation and is retried later."""
        if job.cancel.latched:
            return
        try:
            stored = self._resources.cancellations.get_request(job.submission_id)
        except Exception:
            return
        if stored is not None:
            job.cancel.latch()

    def _start(self, job: _Job) -> None:
        thread = threading.Thread(target=self._work, args=(job,), name=_WORKER_NAME)
        self._last_poll = None
        self._job = job
        self._worker = thread
        thread.start()

    def _collect(self, worker: threading.Thread) -> None:
        worker.join()
        job = self._job
        self._worker = None
        self._job = None
        if job is None or job.outcome is None:
            self._record_failure("WorkerLeftNoResult")
            return
        self._apply(job.submission_id, job.outcome)

    def _apply(self, submission_id: str, outcome: LaneOutcome) -> None:
        entry = self._ledger.setdefault(submission_id, LedgerEntry())
        entry.last = outcome
        entry.attempts += 1
        if outcome.kind == "RESOLVED":
            entry.state = "RESOLVED"
        elif outcome.kind == "PARKED":
            entry.state = "PARKED"
        elif outcome.kind == "COUNTED":
            entry.counted += 1
            if entry.counted >= _COUNTED_LIMIT:
                entry.state = "PARKED"
            else:
                entry.due = self._clock() + _RETRY_DELAY
        else:
            entry.due = self._clock() + _RETRY_DELAY

    def _scan(self, now: float) -> _Job | None:
        """Select the first due submission, or None; busy storage ends the scan quietly."""
        foreign: list[str] = []
        try:
            selected = self._select(now, foreign)
        except StorageUnavailable:
            return None
        for submission_id in foreign:
            entry = self._ledger.setdefault(submission_id, LedgerEntry())
            entry.state = "PARKED"
            entry.foreign = True
        return selected

    def _select(self, now: float, foreign: list[str]) -> _Job | None:
        cursor: FixtureSubmissionCursor | None = None
        for _ in range(_PAGE_LIMIT):
            page = self._resources.submissions.list_submissions(limit=_PAGE_SIZE, cursor=cursor)
            for summary in page.summaries:
                submission_id = summary.receipt.submission_id
                entry = self._ledger.get(submission_id)
                if entry is not None and (entry.state != "ACTIVE" or entry.due > now):
                    continue
                original = self._resources.intents.get_submission_intent(submission_id)
                if original is None:
                    return _Job(submission_id, None)
                if original.intent.owner_identity != self._identity:
                    foreign.append(submission_id)
                    continue
                return _Job(submission_id, original)
            if page.next_cursor is None:
                return None
            cursor = page.next_cursor
        return None

    def _work(self, job: _Job) -> None:
        try:
            job.outcome = self._attempt(job)
        except Exception as error:
            job.outcome = self._error_outcome(job, error)

    def _attempt(self, job: _Job) -> LaneOutcome:
        admission = self._admission
        head = admission.check()
        if head is None or not admission.start_history_admits(head, self._start_command_id):
            return LaneOutcome("UNCOUNTED", "NOT_ADMITTED")
        original = job.original
        if original is None:
            try:
                requested = self._resources.cancellations.get_request(job.submission_id)
            except StorageUnavailable:
                return LaneOutcome("UNCOUNTED", "CANCELLATION_UNAVAILABLE")
            if requested is not None:
                return LaneOutcome("RESOLVED", "CANCELLED_BEFORE_INTENT")
            intent = self._mint(job, head)
            if intent is None:
                return LaneOutcome("UNCOUNTED", "NOT_ADMITTED")
        else:
            intent = original.intent
        job.intent = intent
        job.observation_id = self._observation_id(intent.intent_id)
        if admission.closed:
            return LaneOutcome("UNCOUNTED", "NOT_ADMITTED")
        with self._resources.binder.bind(intent, fixture_test_only=True) as bound:
            self._poll_cancellation(job)
            visit = self._run_visit(bound, job.observation_id, job.cancel)
        return self._visit_outcome(job, visit)

    def _mint(self, job: _Job, head: RuntimeControlHead) -> FixtureDispatchIntent | None:
        if self._admission.closed:
            return None
        with self._resources.preparer.prepare(job.submission_id) as prepared:
            result = FixturePreparationResult.model_validate_json(
                prepared.result.model_dump_json(warnings=False)
            )
            spec = FixtureTaskSpec.model_validate_json(
                prepared.spec.model_dump_json(warnings=False)
            )
        if spec.digest != result.spec_sha256 or result.receipt.submission_id != job.submission_id:
            raise _Mismatch("preparation result does not match the prepared spec")
        return FixtureDispatchIntent(
            test_only=True,
            intent_id=intent_id_for(
                self._identity.runtime_id, self._identity.generation, job.submission_id
            ),
            submission_receipt=result.receipt,
            owner_identity=self._identity,
            control_revision=head.revision,
            start_command_id=self._start_command_id,
            requested_at=datetime.now(UTC),
            spec_sha256=result.spec_sha256,
            history_sha256=result.history_sha256,
            prepared_project_revision=result.prepared_project_revision,
            snapshot_id=result.snapshot_id,
            relative_task_root=result.relative_task_root,
        )

    def _observation_id(self, intent_id: str) -> str:
        observations = self._resources.observations
        generation = self._identity.generation
        page = observations.list_observations(intent_id=intent_id, limit=_PAGE_SIZE)
        attempt = len(page.summaries)
        increases = 0
        while True:
            candidate = observation_id_for(generation, intent_id, attempt)
            if observations.get_observation(candidate) is None:
                return candidate
            if increases >= _ID_INCREASES:
                raise _IdExhausted("observation ID range is exhausted")
            attempt += 1
            increases += 1

    def _run_visit(
        self,
        bound: BoundFixtureDispatchIntent,
        observation_id: str,
        user_cancel: _UserCancel | None = None,
    ) -> FixtureDispatchVisit:
        """Run the visit on a loop and default executor this thread owns and fully drains."""
        latch = _UserCancel() if user_cancel is None else user_cancel
        loop = asyncio.new_event_loop()
        executor = ThreadPoolExecutor(thread_name_prefix=_EXECUTOR_PREFIX)
        loop.set_default_executor(executor)
        try:
            asyncio.set_event_loop(loop)

            async def run() -> FixtureDispatchVisit:
                user_event = asyncio.Event()
                latch.register(user_event, asyncio.get_running_loop())
                loop = asyncio.get_running_loop()
                scenario = self._seam.scenario
                spec_scenario: FixtureScenario = "SUCCESS"
                if scenario is None:
                    try:
                        spec_scenario = bound.preparation.spec.fixture_scenario
                    except AttributeError:
                        # A private drain-test seam can supply a dummy bound value.
                        spec_scenario = "SUCCESS"
                    scenario = _fake_scenario(spec_scenario)
                execution_gate = self._seam.execution_gate
                hold_timer: asyncio.TimerHandle | None = None
                if (
                    execution_gate is None
                    and spec_scenario == "HOLD"
                    and self._seam.scenario is None
                ):
                    execution_gate = asyncio.Event()
                    hold_timer = loop.call_later(FIXTURE_HOLD_SECONDS, execution_gate.set)
                try:
                    return await visit_bound_fixture_dispatch(
                        bound,
                        observation_id,
                        resources=self._resources,
                        admission=self._admission,
                        scenario=scenario,
                        execution_gate=execution_gate,
                        user_cancellation=user_event,
                        fixture_test_only=True,
                    )
                finally:
                    if hold_timer is not None:
                        hold_timer.cancel()
                    latch.deregister()

            return loop.run_until_complete(run())
        finally:
            try:
                _cancel_remaining(loop)
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                try:
                    executor.shutdown(wait=True)
                finally:
                    asyncio.set_event_loop(None)
                    loop.close()

    @staticmethod
    def _visit_outcome(job: _Job, visit: FixtureDispatchVisit) -> LaneOutcome:
        status = visit.runner_observation.status
        support = visit.audit.support
        detail = f"{status}/{support}"
        registered = job.original is None
        if status == "CLOSED" and support == "JOURNAL_CLOSURE":
            return LaneOutcome("RESOLVED", detail, registered, True)
        if status in ("WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH"):
            return LaneOutcome("PARKED", detail, registered, True)
        return LaneOutcome("COUNTED", detail, registered, True)

    def _error_outcome(self, job: _Job, error: Exception) -> LaneOutcome:
        name = type(error).__name__
        if isinstance(error, DispatchIntentStoreFull | DispatchObservationStoreFull):
            return LaneOutcome("PARKED", name)
        try:
            intent_registered = (
                job.original is None
                and job.intent is not None
                and self._resources.intents.get_submission_intent(job.submission_id) is not None
            )
            observation_registered = (
                job.observation_id is not None
                and self._resources.observations.get_observation(job.observation_id) is not None
            )
        except Exception:
            return LaneOutcome("COUNTED", name)
        if intent_registered or observation_registered:
            return LaneOutcome("COUNTED", name, intent_registered, observation_registered)
        if isinstance(
            error, FixtureDispatchVisitNotAdmitted | FixturePreparationBusy | StorageUnavailable
        ):
            return LaneOutcome("UNCOUNTED", name)
        return LaneOutcome("COUNTED", name)


def _cancel_remaining(loop: asyncio.AbstractEventLoop) -> None:
    tasks = [task for task in asyncio.all_tasks(loop) if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))


def _fake_scenario(scenario: FixtureScenario) -> FakeScenario:
    """Map an immutable Task scenario onto the supported fake adapter behavior."""
    if scenario == "PROVIDER_AUTH_ERROR":
        return "AUTHENTICATION"
    return "SUCCESS"


__all__ = [
    "FixtureDispatchLane",
    "FixtureDispatchLaneSeam",
    "LaneOutcome",
    "LedgerEntry",
    "intent_id_for",
    "observation_id_for",
]
