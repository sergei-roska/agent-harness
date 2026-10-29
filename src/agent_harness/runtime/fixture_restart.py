"""Read-only classification gate for restarting a fixture Runtime with retained history."""

from __future__ import annotations

import stat
from dataclasses import dataclass
from pathlib import Path

from agent_harness.contracts import ArtifactReference
from agent_harness.contracts.evaluation import decode_evaluation_report
from agent_harness.control_plane.fixture_dispatch_binding import (
    BoundFixtureDispatchIntent,
    FixtureDispatchBindingError,
    FixtureDispatchBindingMissing,
)
from agent_harness.control_plane.fixture_observation_audit import (
    FixtureObservationAuditError,
    _validate_bundle,
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationBusy,
    FixturePreparationError,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.core.run_projection import (
    RunProjectionError,
    is_settled_known_outcome,
    is_terminal_projection_fixed_point,
)
from agent_harness.runtime import fixture_resources as _safety
from agent_harness.runtime.fixture_resources import FixtureRuntimeResources
from agent_harness.runtime.fixture_task_resources import (
    _FORMATS as _TASK_FORMATS,
)
from agent_harness.runtime.fixture_task_resources import (
    FixtureTaskResourceError,
    FixtureTaskResourceMissing,
    FixtureTaskResources,
    open_existing_fixture_task_resources,
)
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.state.artifacts import read_verified_artifact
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
from agent_harness.state.execution import ArtifactHistoryError
from agent_harness.state.interfaces import StorageCorruptionError, UnsupportedStorageFormat
from agent_harness.state.invocations import ProviderInvocationRecord
from agent_harness.state.tasks import TaskKey, immutable_task_inputs

_PAGE_SIZE = 64
_MAX_PAGES = 16


class FixtureRestartError(Exception):
    """Base error for a fixture retained-history assessment."""


class FixtureRestartInvalidInput(FixtureRestartError):
    """The explicit gate, resources, or retained Runtime lease is invalid."""


class FixtureRestartConflict(FixtureRestartError):
    """Retained indexes or pinned facts disagree."""


@dataclass(frozen=True, slots=True)
class FixtureRestartTaskRunRevision:
    submission_id: str
    intent_id: str
    task_revision: int
    run_revision: int


@dataclass(frozen=True, slots=True)
class _Unresolved:
    """One consistent original whose execution has no journal-verified closure."""

    submission_id: str
    intent_id: str
    shape: str
    task_revision: int | None
    run_revision: int | None
    invocation_phase: str | None


@dataclass(frozen=True, slots=True)
class FixtureRestartAssessment:
    runtime_id: str
    intent_watermark: int
    observation_watermark: int
    settled_submission_ids: tuple[str, ...]
    unresolved_submission_ids: tuple[str, ...]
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

    selections = tuple(
        sorted(
            (item for item in first if isinstance(item, FixtureRestartTaskRunRevision)),
            key=lambda item: item.submission_id,
        )
    )
    unresolved = tuple(
        sorted(item.submission_id for item in first if isinstance(item, _Unresolved))
    )
    return FixtureRestartAssessment(
        runtime_id=resources.runtime_id,
        intent_watermark=intent_watermark,
        observation_watermark=observation_watermark,
        settled_submission_ids=tuple(item.submission_id for item in selections),
        unresolved_submission_ids=unresolved,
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
    tuple[FixtureRestartTaskRunRevision | _Unresolved, ...],
    tuple[tuple[str, tuple[tuple[str, tuple[int, int]], ...]], ...],
]:
    verdicts: list[FixtureRestartTaskRunRevision | _Unresolved] = []
    identities: list[tuple[str, tuple[tuple[str, tuple[int, int]], ...]]] = []
    for original in originals:
        _validate_boundary(resources, lease)
        submission_id = original.receipt.submission_id
        try:
            with resources.binder.bind(original.intent, fixture_test_only=True) as bound:
                task_resources: FixtureTaskResources | None
                try:
                    task_resources = open_existing_fixture_task_resources(
                        bound.preparation, fixture_test_only=True
                    )
                except (FixtureTaskResourceMissing, UnsupportedStorageFormat) as error:
                    if not _task_stores_uninitialized(bound.preparation.state_directory):
                        raise FixtureRestartConflict(
                            "retained Task stores are incomplete or unsupported"
                        ) from error
                    task_resources = None
                    verdict: FixtureRestartTaskRunRevision | _Unresolved = _Unresolved(
                        submission_id=submission_id,
                        intent_id=original.receipt.intent_id,
                        shape="NO_TASK_STORE",
                        task_revision=None,
                        run_revision=None,
                        invocation_phase=None,
                    )
                else:
                    verdict = _classify(bound, task_resources)
                for observation_id in observations[original.receipt.intent_id]:
                    try:
                        audit = audit_fixture_dispatch_observation(
                            bound,
                            observation_id,
                            observations=resources.observations,
                            control=resources.control,
                            tasks=None if task_resources is None else task_resources.tasks,
                            runs=None if task_resources is None else task_resources.runs,
                            invocations=(
                                None if task_resources is None else task_resources.invocations
                            ),
                            fixture_test_only=True,
                        )
                    except FixtureObservationAuditError as error:
                        raise FixtureRestartConflict(
                            "retained observation conflicts with retained facts"
                        ) from error
                    if isinstance(verdict, _Unresolved) and audit.claimed_status == "CLOSED":
                        raise FixtureRestartConflict(
                            "retained observation claims closure without journal closure"
                        )
                if task_resources is not None:
                    task_resources.validate()
                bound.validate()
                _validate_boundary(resources, lease)
                verdicts.append(verdict)
                identities.append(
                    (
                        submission_id,
                        ()
                        if task_resources is None
                        else tuple(sorted(task_resources._identities.items())),
                    )
                )
        except FixtureRestartError:
            raise
        except (FixtureDispatchBindingMissing, FixtureDispatchBindingError) as error:
            raise FixtureRestartConflict("retained dispatch binding is inconsistent") from error
        except FixturePreparationBusy:
            raise
        except FixturePreparationError as error:
            raise FixtureRestartConflict("retained preparation is inconsistent") from error
        except (StorageCorruptionError, UnsupportedStorageFormat) as error:
            raise FixtureRestartConflict(
                "retained fixture store is corrupt or unsupported"
            ) from error
        except FixtureTaskResourceError as error:
            raise FixtureRestartConflict("retained Task resource identity is unsafe") from error
    return tuple(verdicts), tuple(identities)


def _task_stores_uninitialized(root: Path) -> bool:
    """Report, read-only, whether no Task fact can exist in a retained Task root.

    The fixed Task database is created before any Task, Run or invocation write, so an
    absent or zero-length (no committed header) Task database means nothing was recorded.
    Every other fixed file must be absent, zero-length or a database of its own format, and
    every SQLite companion must be safe; anything else is not a never-initialized store.
    """
    try:
        info = root.lstat()
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    if not _safety._safe_mode(info, directory=True):
        return False
    tasks_initialized = False
    for name, fmt in _TASK_FORMATS.items():
        path = root / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return False
        if not _safety._safe_mode(info, directory=False):
            return False
        if info.st_size == 0:
            continue
        try:
            _safety._read_header(path, _safety._identity(info), fmt)
        except (UnsupportedStorageFormat, _safety.FixtureRuntimeResourceError):
            return False
        tasks_initialized = tasks_initialized or name == "tasks.sqlite"
    for name in _TASK_FORMATS:
        for suffix in _safety._COMPANIONS:
            try:
                info = (root / f"{name}{suffix}").lstat()
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return False
            if not stat.S_ISREG(info.st_mode) or not _safety._safe_mode(info, directory=False):
                return False
    return not tasks_initialized


_TERMINAL_STATES = ("COMPLETED", "FAILED", "CANCELLED")
_REPORT_MEDIA_TYPE = "application/json"


def _classify(
    bound: BoundFixtureDispatchIntent, task_resources: FixtureTaskResources
) -> FixtureRestartTaskRunRevision | _Unresolved:
    """Classify one original: SETTLED, UNRESOLVED (returned), or CONFLICT (raised)."""
    preparation = bound.preparation
    spec = preparation.spec
    original = bound.original
    attempt_id = spec.run.attempts[0].attempt_id
    try:
        task_resources.validate()
        task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
        initial_task = task_resources.tasks.get_task_revision(task_key, 1)
        current_task = task_resources.tasks.get_task(task_key)
        initial_run = task_resources.runs.get_run_revision(spec.scope, 1)
        current_run = task_resources.runs.get_run_bundle(spec.scope)
        invocation = task_resources.invocations.get_invocation_for_attempt(spec.scope, attempt_id)
        if invocation is not None:
            if type(invocation) is not ProviderInvocationRecord:
                raise FixtureRestartConflict("retained provider invocation is malformed")
            invocation = ProviderInvocationRecord.model_validate_json(invocation.model_dump_json())

        def unresolved(shape: str) -> _Unresolved:
            return _Unresolved(
                submission_id=original.receipt.submission_id,
                intent_id=original.receipt.intent_id,
                shape=shape,
                task_revision=None if current_task is None else current_task.storage_revision,
                run_revision=None if current_run is None else current_run.storage_revision,
                invocation_phase=None if invocation is None else invocation.phase,
            )

        if initial_task is None or current_task is None:
            if (
                initial_task is not None
                or current_task is not None
                or initial_run is not None
                or current_run is not None
                or invocation is not None
            ):
                raise FixtureRestartConflict("retained Run or invocation exists without a Task")
            return unresolved("NO_TASK")
        current_task_receipt = task_resources.tasks.get_task_revision(
            task_key, current_task.storage_revision
        )
        if current_task_receipt is None or current_task_receipt.stored != current_task:
            raise FixtureRestartConflict("current Task head disagrees with its receipt")
        if (
            initial_task.stored.storage_revision != 1
            or initial_task.stored.key != task_key
            or current_task.storage_revision != current_task_receipt.stored.storage_revision
        ):
            raise FixtureRestartConflict("selected Task or Run revision identity is invalid")
        task = current_task.task
        if (
            initial_task.stored.task != spec.task
            or initial_task.stored.current_run is not None
            or initial_task.stored.closure is not None
            or initial_task.stored.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
            or immutable_task_inputs(task) != immutable_task_inputs(spec.task)
            or current_task.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
            or current_task.current_run not in (None, spec.scope)
        ):
            raise FixtureRestartConflict("retained Task does not match the prepared spec")

        bundle = None
        if (initial_run is None) != (current_run is None):
            raise FixtureRestartConflict("retained Run revisions are inconsistent")
        if initial_run is not None and current_run is not None:
            current_run_receipt = task_resources.runs.get_run_revision(
                spec.scope, current_run.storage_revision
            )
            if current_run_receipt is None or current_run_receipt.stored != current_run:
                raise FixtureRestartConflict("current Run head disagrees with its receipt")
            if (
                initial_run.stored.storage_revision != 1
                or initial_run.stored.scope != spec.scope
                or current_run.storage_revision != current_run_receipt.stored.storage_revision
                or current_run.scope != spec.scope
            ):
                raise FixtureRestartConflict("selected Task or Run revision identity is invalid")
            _validate_bundle(initial_run.stored.bundle, spec)
            if initial_run.stored.bundle != spec.run:
                raise FixtureRestartConflict("initial Run does not exactly match the prepared spec")
            _validate_bundle(current_run.bundle, spec)
            bundle = current_run.bundle
        if invocation is not None and (
            invocation.plan != spec.invocation_plan
            or invocation.key.scope != spec.scope
            or invocation.key.attempt_id != attempt_id
        ):
            raise FixtureRestartConflict("retained provider invocation does not match the spec")

        closure = current_task.closure
        if task.state in _TERMINAL_STATES:
            if (
                closure is None
                or current_run is None
                or bundle is None
                or invocation is None
                or current_task.current_run != spec.scope
                or closure.run_storage_revision != current_run.storage_revision
                or closure.run_state != bundle.run.state
                or closure.attempt_id != attempt_id
                or bundle.run.state not in _TERMINAL_STATES
                or invocation.phase != "RECEIVED"
                or invocation.receipt is None
                or invocation.receipt.fingerprint != closure.invocation_fingerprint
            ):
                raise FixtureRestartConflict("retained terminal Task disagrees with its Run")
            return FixtureRestartTaskRunRevision(
                submission_id=original.receipt.submission_id,
                intent_id=original.receipt.intent_id,
                task_revision=current_task.storage_revision,
                run_revision=current_run.storage_revision,
            )

        if closure is not None or task.state not in ("PENDING", "RUNNING"):
            raise FixtureRestartConflict("retained nonterminal Task state is inconsistent")
        if task.state == "PENDING":
            if (
                current_task != initial_task.stored
                or invocation is not None
                or (current_run is not None and current_run.storage_revision != 1)
            ):
                raise FixtureRestartConflict("retained pending Task state is inconsistent")
            return unresolved("TASK_CREATED")
        if current_task.current_run != spec.scope or bundle is None:
            raise FixtureRestartConflict("retained attached Task has no matching Run")
        if invocation is None:
            _require_unpublished(task, bundle)
            return unresolved("ATTACHED")
        if invocation.phase != "RECEIVED":
            _require_unpublished(task, bundle)
            return unresolved(invocation.phase)
        settled = _is_settled(invocation)
        if not settled:
            _require_unpublished(task, bundle)
            return unresolved("UNSETTLED_RECEIPT")
        if bundle.run.state in _TERMINAL_STATES and not is_terminal_projection_fixed_point(
            bundle, invocation
        ):
            raise FixtureRestartConflict("terminal Run is not the projection of its receipt")
        _require_publication(spec, task, bundle, invocation, task_resources)
        return unresolved("SETTLED_RECEIPT")
    except FixtureRestartError:
        raise
    except FixtureObservationAuditError as error:
        raise FixtureRestartConflict("retained Run pins do not match the prepared spec") from error
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise FixtureRestartConflict("retained closure facts are malformed") from error


def _is_settled(invocation: ProviderInvocationRecord) -> bool:
    try:
        return is_settled_known_outcome(invocation)
    except RunProjectionError as error:
        raise FixtureRestartConflict("retained receipt contradicts its action records") from error


def _require_unpublished(task: object, bundle: object) -> None:
    """Before a settled receipt nothing may be published and the Run is not terminal."""
    from agent_harness.contracts import ExecutionBundle, TaskRecord

    if (
        not isinstance(task, TaskRecord)
        or not isinstance(bundle, ExecutionBundle)
        or bundle.run.state in _TERMINAL_STATES
        or bundle.artifacts
        or task.result_artifact_refs
        or task.validation_artifact_refs
    ):
        raise FixtureRestartConflict("retained Run or Task is ahead of its invocation")


def _require_publication(
    spec: FixtureTaskSpec,
    task: object,
    bundle: object,
    invocation: ProviderInvocationRecord,
    task_resources: FixtureTaskResources,
) -> None:
    """Published results and report must match the receipt, the spec and verified bytes."""
    from agent_harness.contracts import ExecutionBundle, TaskRecord

    if not isinstance(task, TaskRecord) or not isinstance(bundle, ExecutionBundle):
        raise FixtureRestartConflict("retained closure facts are malformed")
    assert invocation.receipt is not None
    result = invocation.receipt.response.exchange.result
    assert result is not None
    if result.outcome != "SUCCEEDED":
        if bundle.artifacts or task.result_artifact_refs or task.validation_artifact_refs:
            raise FixtureRestartConflict("retained artifacts exist for a non-successful receipt")
        return
    outputs = {item.record.artifact_id: item for item in spec.outputs}
    results = tuple(
        ArtifactReference(artifact_id=item.record.artifact_id, scope=spec.scope)
        for item in spec.outputs
    )
    report = ArtifactReference(artifact_id=spec.report_artifact_id, scope=spec.scope)
    declared = task.result_artifact_refs
    validated = task.validation_artifact_refs
    published = tuple(
        ArtifactReference(artifact_id=item.artifact_id, scope=item.scope)
        for item in bundle.artifacts
    )
    if (
        declared != results[: len(declared)]
        or validated not in ((), (report,))
        or (validated and len(declared) != len(results))
        or len(set(published)) != len(published)
        or not set(published) <= {*results, report}
        or not set((*declared, *validated)) <= set(published)
    ):
        raise FixtureRestartConflict("retained published artifacts do not match the spec")
    for artifact, reference in zip(bundle.artifacts, published, strict=True):
        try:
            content = read_verified_artifact(reference, task_resources.runs, task_resources.content)
        except ArtifactHistoryError as error:
            raise FixtureRestartConflict("retained artifact cannot be verified") from error
        if reference == report:
            _require_report(spec, artifact.media_type, artifact.created_at, content)
        else:
            expected = outputs[artifact.artifact_id]
            if artifact != expected.record or content != expected.content:
                raise FixtureRestartConflict("retained result artifact does not match the spec")


def _require_report(
    spec: FixtureTaskSpec, media_type: object, created_at: object, content: bytes
) -> None:
    try:
        report = decode_evaluation_report(content)
    except (TypeError, ValueError) as error:
        raise FixtureRestartConflict("retained evaluation report is invalid") from error
    if (
        media_type != _REPORT_MEDIA_TYPE
        or created_at != spec.report_created_at
        or report.plan != spec.evaluation_plan
        or report.task_input_sha256 != spec.evaluation_plan.task_input_sha256
        or report.project_id != spec.task.project_id
        or report.task_id != spec.task.task_id
        or report.snapshot_id != spec.snapshot.snapshot_id
    ):
        raise FixtureRestartConflict("retained evaluation report does not match the spec")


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
    "assess_fixture_restart",
]
