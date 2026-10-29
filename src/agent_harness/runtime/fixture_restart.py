"""Read-only closure gate for restarting a fixture Runtime with retained history."""

from __future__ import annotations

from dataclasses import dataclass

from agent_harness.control_plane.fixture_dispatch_binding import (
    BoundFixtureDispatchIntent,
    FixtureDispatchBindingError,
    FixtureDispatchBindingMissing,
)
from agent_harness.control_plane.fixture_observation_audit import (
    FixtureObservationAuditConflict,
    FixtureObservationAuditError,
    FixtureObservationAuditMissing,
    _validate_bundle,
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixturePreparationError,
    FixturePreparationMissing,
)
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources
from agent_harness.runtime.fixture_task_resources import (
    FixtureTaskResourceError,
    FixtureTaskResourceMissing,
    FixtureTaskResources,
    open_existing_fixture_task_resources,
)
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.dispatch import (
    FixtureDispatchIntentCursor,
    FixtureDispatchIntentPage,
    FixtureDispatchIntentSummary,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservationCursor,
    FixtureDispatchObservationPage,
    FixtureDispatchObservationSummary,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.interfaces import StorageCorruptionError, UnsupportedStorageFormat
from agent_harness.state.invocations import ProviderInvocationRecord
from agent_harness.state.tasks import TaskKey, immutable_task_inputs

_PAGE_SIZE = 64
_MAX_PAGES = 16


class FixtureRestartError(Exception):
    """Base error for a fixture retained-history assessment."""


class FixtureRestartInvalidInput(FixtureRestartError):
    """The explicit gate, resources, or retained Runtime lease is invalid."""


class FixtureRestartUnresolved(FixtureRestartError):
    """Retained work lacks a journal-verified terminal closure."""


class FixtureRestartConflict(FixtureRestartError):
    """Retained indexes or pinned facts disagree."""


@dataclass(frozen=True, slots=True)
class FixtureRestartTaskRunRevision:
    submission_id: str
    intent_id: str
    task_revision: int
    run_revision: int


@dataclass(frozen=True, slots=True)
class FixtureRestartAssessment:
    runtime_id: str
    intent_watermark: int
    observation_watermark: int
    settled_submission_ids: tuple[str, ...]
    task_run_revisions: tuple[FixtureRestartTaskRunRevision, ...]


def assess_fixture_restart(
    resources: FixtureRuntimeResources,
    lease: LocalOwnerLock,
    *,
    fixture_test_only: bool = False,
) -> FixtureRestartAssessment:
    """Read and verify all retained dispatch work under the held Runtime lease."""
    _validate_inputs(resources, lease, fixture_test_only)
    _validate_boundary(resources, lease)
    originals, intent_watermark = _all_intents(resources)
    observations, observation_watermark = _all_observations(resources)
    exact_originals = _resolve_originals(resources, originals)
    observations_by_intent = _resolve_observations(resources, observations, exact_originals)

    first, first_identities = _assess_all(resources, lease, exact_originals, observations_by_intent)
    _validate_boundary(resources, lease)
    second, second_identities = _assess_all(
        resources, lease, exact_originals, observations_by_intent
    )
    if first != second or first_identities != second_identities:
        raise FixtureRestartConflict("selected Task or Run heads changed during assessment")
    if _intent_watermark(resources) != intent_watermark:
        raise FixtureRestartConflict("dispatch intent inventory changed during assessment")
    if _observation_watermark(resources) != observation_watermark:
        raise FixtureRestartConflict("dispatch observation inventory changed during assessment")
    _validate_boundary(resources, lease)

    selections = tuple(sorted(first, key=lambda item: item.submission_id))
    return FixtureRestartAssessment(
        runtime_id=resources.runtime_id,
        intent_watermark=intent_watermark,
        observation_watermark=observation_watermark,
        settled_submission_ids=tuple(item.submission_id for item in selections),
        task_run_revisions=selections,
    )


def _validate_inputs(resources: object, lease: object, fixture_test_only: object) -> None:
    if type(fixture_test_only) is not bool or fixture_test_only is not True:
        raise FixtureRestartInvalidInput("fixture_test_only must be True")
    if type(resources) is not FixtureRuntimeResources:
        raise FixtureRestartInvalidInput("fixture Runtime resources are invalid")
    if type(lease) is not LocalOwnerLock:
        raise FixtureRestartInvalidInput("Runtime lease is invalid")
    if resources.state_root != lease._state_root:
        raise FixtureRestartInvalidInput("Runtime lease root does not match resources")


def _validate_boundary(resources: FixtureRuntimeResources, lease: LocalOwnerLock) -> None:
    lease.validate()
    resources.validate()


def _all_intents(
    resources: FixtureRuntimeResources,
) -> tuple[tuple[FixtureDispatchIntentSummary, ...], int]:
    summaries: list[FixtureDispatchIntentSummary] = []
    cursor: FixtureDispatchIntentCursor | None = None
    watermark: int | None = None
    for _ in range(_MAX_PAGES):
        page = resources.intents.list_intents(limit=_PAGE_SIZE, cursor=cursor)
        if type(page) is not FixtureDispatchIntentPage or page.runtime_id != resources.runtime_id:
            raise FixtureRestartConflict("dispatch intent page identity is invalid")
        if watermark is None:
            watermark = page.through_sequence
        elif page.through_sequence != watermark:
            raise FixtureRestartConflict("dispatch intent watermark changed during inventory")
        if page.through_sequence > 1024:
            raise FixtureRestartConflict("dispatch intent watermark exceeds its bound")
        if any(type(item) is not FixtureDispatchIntentSummary for item in page.summaries):
            raise FixtureRestartConflict("dispatch intent summary is malformed")
        summaries.extend(page.summaries)
        if page.next_cursor is None:
            break
        if cursor is not None and page.next_cursor.after_sequence <= cursor.after_sequence:
            raise FixtureRestartConflict("dispatch intent pagination did not advance")
        cursor = page.next_cursor
    else:
        raise FixtureRestartConflict("dispatch intent inventory exceeded its page bound")
    selected_watermark = 0 if watermark is None else watermark
    if tuple(item.receipt.sequence for item in summaries) != tuple(
        range(1, selected_watermark + 1)
    ):
        raise FixtureRestartConflict("dispatch intent inventory is incomplete")
    return tuple(summaries), selected_watermark


def _all_observations(
    resources: FixtureRuntimeResources,
) -> tuple[tuple[FixtureDispatchObservationSummary, ...], int]:
    summaries: list[FixtureDispatchObservationSummary] = []
    cursor: FixtureDispatchObservationCursor | None = None
    watermark: int | None = None
    for _ in range(_MAX_PAGES):
        page = resources.observations.list_observations(limit=_PAGE_SIZE, cursor=cursor)
        if (
            type(page) is not FixtureDispatchObservationPage
            or page.runtime_id != resources.runtime_id
            or page.intent_id is not None
        ):
            raise FixtureRestartConflict("dispatch observation page identity is invalid")
        if watermark is None:
            watermark = page.through_sequence
        elif page.through_sequence != watermark:
            raise FixtureRestartConflict("dispatch observation watermark changed during inventory")
        if page.through_sequence > 1024:
            raise FixtureRestartConflict("dispatch observation watermark exceeds its bound")
        if any(type(item) is not FixtureDispatchObservationSummary for item in page.summaries):
            raise FixtureRestartConflict("dispatch observation summary is malformed")
        summaries.extend(page.summaries)
        if page.next_cursor is None:
            break
        if cursor is not None and page.next_cursor.after_sequence <= cursor.after_sequence:
            raise FixtureRestartConflict("dispatch observation pagination did not advance")
        cursor = page.next_cursor
    else:
        raise FixtureRestartConflict("dispatch observation inventory exceeded its page bound")
    selected_watermark = 0 if watermark is None else watermark
    if tuple(item.receipt.sequence for item in summaries) != tuple(
        range(1, selected_watermark + 1)
    ):
        raise FixtureRestartConflict("dispatch observation inventory is incomplete")
    return tuple(summaries), selected_watermark


def _resolve_originals(
    resources: FixtureRuntimeResources,
    summaries: tuple[FixtureDispatchIntentSummary, ...],
) -> tuple[StoredFixtureDispatchIntent, ...]:
    values: list[StoredFixtureDispatchIntent] = []
    submission_ids: set[str] = set()
    task_scopes: set[tuple[str, str]] = set()
    for summary in summaries:
        receipt = summary.receipt
        by_id = resources.intents.get_intent(receipt.intent_id)
        by_submission = resources.intents.get_submission_intent(receipt.submission_id)
        if (
            type(by_id) is not StoredFixtureDispatchIntent
            or type(by_submission) is not StoredFixtureDispatchIntent
            or by_id != by_submission
            or by_id.receipt != receipt
            or by_id.intent.owner_identity.runtime_id != resources.runtime_id
            or by_id.intent.owner_identity.generation != summary.owner_generation
            or by_id.intent.requested_at != summary.requested_at
            or by_id.intent.spec_sha256 != summary.spec_sha256
            or by_id.intent.history_sha256 != summary.history_sha256
        ):
            raise FixtureRestartConflict("retained intent indexes do not match inventory")
        task_key = (receipt.scope.project_id, receipt.scope.task_id)
        if receipt.submission_id in submission_ids or task_key in task_scopes:
            raise FixtureRestartConflict("retained submissions or Task scopes are ambiguous")
        submission_ids.add(receipt.submission_id)
        task_scopes.add(task_key)
        values.append(by_id)
    return tuple(values)


def _resolve_observations(
    resources: FixtureRuntimeResources,
    summaries: tuple[FixtureDispatchObservationSummary, ...],
    originals: tuple[StoredFixtureDispatchIntent, ...],
) -> dict[str, tuple[str, ...]]:
    originals_by_id = {item.receipt.intent_id: item for item in originals}
    by_intent: dict[str, list[str]] = {key: [] for key in originals_by_id}
    for summary in summaries:
        receipt = summary.receipt
        original = originals_by_id.get(receipt.intent_receipt.intent_id)
        stored = resources.observations.get_observation(receipt.observation_id)
        if (
            original is None
            or type(stored) is not StoredFixtureDispatchObservation
            or stored.receipt != receipt
            or stored.observation.original != original
            or receipt.intent_receipt != original.receipt
            or stored.observation.observer_identity.runtime_id != resources.runtime_id
            or stored.observation.observer_identity.generation != summary.observer_generation
            or stored.observation.observed_at != summary.observed_at
            or stored.observation.runner_observation != summary.runner_observation
        ):
            raise FixtureRestartConflict("retained observation is orphaned or inconsistent")
        by_intent[original.receipt.intent_id].append(receipt.observation_id)
    return {key: tuple(values) for key, values in by_intent.items()}


def _assess_all(
    resources: FixtureRuntimeResources,
    lease: LocalOwnerLock,
    originals: tuple[StoredFixtureDispatchIntent, ...],
    observations: dict[str, tuple[str, ...]],
) -> tuple[
    tuple[FixtureRestartTaskRunRevision, ...],
    tuple[tuple[str, tuple[tuple[str, tuple[int, int]], ...]], ...],
]:
    selected: list[FixtureRestartTaskRunRevision] = []
    identities: list[tuple[str, tuple[tuple[str, tuple[int, int]], ...]]] = []
    for original in originals:
        _validate_boundary(resources, lease)
        try:
            with resources.binder.bind(original.intent, fixture_test_only=True) as bound:
                try:
                    task_resources = open_existing_fixture_task_resources(
                        bound.preparation, fixture_test_only=True
                    )
                except FixtureTaskResourceMissing as error:
                    raise FixtureRestartUnresolved(
                        "retained Task business stores are missing"
                    ) from error
                revision = _verify_closure(bound, task_resources)
                for observation_id in observations[original.receipt.intent_id]:
                    try:
                        audit_fixture_dispatch_observation(
                            bound,
                            observation_id,
                            observations=resources.observations,
                            control=resources.control,
                            tasks=task_resources.tasks,
                            runs=task_resources.runs,
                            invocations=task_resources.invocations,
                            fixture_test_only=True,
                        )
                    except FixtureObservationAuditMissing as error:
                        raise FixtureRestartUnresolved(
                            "retained observation history is incomplete"
                        ) from error
                    except FixtureObservationAuditConflict as error:
                        raise FixtureRestartConflict(
                            "retained observation conflicts with journal closure"
                        ) from error
                    except FixtureObservationAuditError as error:
                        raise FixtureRestartConflict(
                            "retained observation cannot be audited"
                        ) from error
                task_resources.validate()
                bound.validate()
                _validate_boundary(resources, lease)
                selected.append(
                    FixtureRestartTaskRunRevision(
                        submission_id=original.receipt.submission_id,
                        intent_id=original.receipt.intent_id,
                        task_revision=revision[0],
                        run_revision=revision[1],
                    )
                )
                identities.append(
                    (
                        original.receipt.submission_id,
                        tuple(sorted(task_resources._identities.items())),
                    )
                )
        except FixtureRestartError:
            raise
        except FixtureDispatchBindingMissing as error:
            raise FixtureRestartUnresolved(
                "retained submission or historical control fact is missing"
            ) from error
        except FixtureDispatchBindingError as error:
            raise FixtureRestartConflict("retained dispatch binding is inconsistent") from error
        except FixturePreparationBusy:
            raise
        except FixturePreparationMissing as error:
            raise FixtureRestartUnresolved("retained submission is missing") from error
        except FixturePreparationError as error:
            raise FixtureRestartConflict("retained preparation is inconsistent") from error
        except (StorageCorruptionError, UnsupportedStorageFormat) as error:
            raise FixtureRestartConflict(
                "retained fixture store is corrupt or unsupported"
            ) from error
        except FixtureTaskResourceError as error:
            raise FixtureRestartConflict("retained Task resource identity is unsafe") from error
    return tuple(selected), tuple(identities)


def _verify_closure(
    bound: BoundFixtureDispatchIntent, task_resources: FixtureTaskResources
) -> tuple[int, int]:
    preparation = bound.preparation
    spec = preparation.spec
    try:
        task_resources.validate()
        task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        initial_task = task_resources.tasks.get_task_revision(task_key, 1)
        current_task = task_resources.tasks.get_task(task_key)
        if initial_task is None or current_task is None:
            raise FixtureRestartUnresolved("retained Task closure is incomplete")
        current_task_receipt = task_resources.tasks.get_task_revision(
            task_key, current_task.storage_revision
        )
        if current_task_receipt is None or current_task_receipt.stored != current_task:
            raise FixtureRestartConflict("current Task head disagrees with its receipt")
        initial_run = task_resources.runs.get_run_revision(spec.scope, 1)
        current_run = task_resources.runs.get_run_bundle(spec.scope)
        if initial_run is None or current_run is None:
            raise FixtureRestartUnresolved("retained Run closure is incomplete")
        current_run_receipt = task_resources.runs.get_run_revision(
            spec.scope, current_run.storage_revision
        )
        if current_run_receipt is None or current_run_receipt.stored != current_run:
            raise FixtureRestartConflict("current Run head disagrees with its receipt")
        if (
            initial_task.stored.storage_revision != 1
            or initial_task.stored.key != task_key
            or initial_run.stored.storage_revision != 1
            or initial_run.stored.scope != spec.scope
            or current_task.storage_revision != current_task_receipt.stored.storage_revision
            or current_run.storage_revision != current_run_receipt.stored.storage_revision
            or current_run.scope != spec.scope
        ):
            raise FixtureRestartConflict("selected Task or Run revision identity is invalid")
        invocation = task_resources.invocations.get_invocation_for_attempt(
            spec.scope, spec.run.attempts[0].attempt_id
        )
        if invocation is None:
            raise FixtureRestartUnresolved("retained provider invocation is missing")
        if type(invocation) is not ProviderInvocationRecord:
            raise FixtureRestartConflict("retained provider invocation is malformed")
        invocation = ProviderInvocationRecord.model_validate_json(invocation.model_dump_json())
        task = current_task.task
        closure = current_task.closure
        bundle = current_run.bundle
        _validate_bundle(initial_run.stored.bundle, spec)
        if initial_run.stored.bundle != spec.run:
            raise FixtureRestartConflict("initial Run does not exactly match the prepared spec")
        _validate_bundle(bundle, spec)
        if (
            initial_task.stored.task != spec.task
            or initial_task.stored.current_run is not None
            or initial_task.stored.closure is not None
            or initial_task.stored.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
            or immutable_task_inputs(task) != immutable_task_inputs(spec.task)
            or current_task.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
            or current_task.current_run != spec.scope
            or task.state not in ("COMPLETED", "FAILED", "CANCELLED")
            or closure is None
            or closure.run_storage_revision != current_run.storage_revision
            or closure.run_state != bundle.run.state
            or closure.attempt_id != spec.run.attempts[0].attempt_id
            or bundle.snapshot != spec.snapshot
            or bundle.run.state not in ("COMPLETED", "FAILED", "CANCELLED")
            or invocation.plan != spec.invocation_plan
            or invocation.phase != "RECEIVED"
            or invocation.receipt is None
            or invocation.receipt.fingerprint != closure.invocation_fingerprint
            or invocation.key.scope != spec.scope
            or invocation.key.attempt_id != closure.attempt_id
        ):
            raise FixtureRestartUnresolved("retained work is not journal-verified closure")
        return current_task.storage_revision, current_run.storage_revision
    except FixtureRestartError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise FixtureRestartConflict("retained closure facts are malformed") from error


def _intent_watermark(resources: FixtureRuntimeResources) -> int:
    page = resources.intents.list_intents(limit=1)
    if type(page) is not FixtureDispatchIntentPage or page.runtime_id != resources.runtime_id:
        raise FixtureRestartConflict("dispatch intent head is malformed")
    return page.through_sequence


def _observation_watermark(resources: FixtureRuntimeResources) -> int:
    page = resources.observations.list_observations(limit=1)
    if (
        type(page) is not FixtureDispatchObservationPage
        or page.runtime_id != resources.runtime_id
        or page.intent_id is not None
    ):
        raise FixtureRestartConflict("dispatch observation head is malformed")
    return page.through_sequence


__all__ = [
    "FixtureRestartAssessment",
    "FixtureRestartConflict",
    "FixtureRestartError",
    "FixtureRestartInvalidInput",
    "FixtureRestartTaskRunRevision",
    "FixtureRestartUnresolved",
    "assess_fixture_restart",
]
