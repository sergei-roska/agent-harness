"""Read-only classification gate for restarting a fixture Runtime with retained history."""

from __future__ import annotations

import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path

from agent_harness.contracts import ArtifactReference, TaskRecord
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
from agent_harness.core.evaluation import EvaluationValidationError, evaluate_fixture_task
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
from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_execution import SQLiteExecutionStore
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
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
                uninitialized_identities: tuple[tuple[str, tuple[int, int]], ...] | None = None
                try:
                    task_resources = open_existing_fixture_task_resources(
                        bound.preparation, fixture_test_only=True
                    )
                except (FixtureTaskResourceMissing, UnsupportedStorageFormat) as error:
                    uninitialized_identities = _task_stores_uninitialized(
                        bound.preparation.state_directory, bound.preparation.spec
                    )
                    if uninitialized_identities is None:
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
                if task_resources is None:
                    assert uninitialized_identities is not None
                    selected_identities = uninitialized_identities
                else:
                    selected_identities = tuple(sorted(task_resources._identities.items()))
                identities.append((submission_id, selected_identities))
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


def _task_stores_uninitialized(
    root: Path, spec: FixtureTaskSpec
) -> tuple[tuple[str, tuple[int, int]], ...] | None:
    """Validate a legitimate Task-store initialization prefix without creating any store.

    The stores are created strictly in _TASK_FORMATS order, each with its initialization
    committed before the next file exists, so a crash leaves a prefix of that order whose
    last file may be a zero-length (not yet initialized) store. Every initialized store is
    opened read-only, checked against its format and the bound spec, and required to have
    no execution, invocation or artifact facts. At most one zero-length file is accepted,
    only as the last present store and never for configuration.sqlite (the preparation
    completes it before any intent exists). Identities are returned for the assessment's
    second-pass comparison.
    """
    try:
        info = root.lstat()
    except FileNotFoundError:
        return ()
    except (OSError, ValueError):
        return None
    if not _safety._safe_mode(info, directory=True):
        return None

    identities: dict[str, tuple[int, int]] = {".": _safety._identity(info)}
    paths: dict[str, tuple[Path, int, int]] = {}
    existing: list[str] = []
    zero_length: list[str] = []
    for name, (application_id, version) in _TASK_FORMATS.items():
        path = root / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return None
        if not _safety._safe_mode(info, directory=False):
            return None
        identity = _safety._identity(info)
        identities[name] = identity
        existing.append(name)
        if info.st_size == 0:
            zero_length.append(name)
            continue
        if name == "tasks.sqlite":
            return None
        try:
            _safety._read_header(path, identity, (application_id, version))
        except (UnsupportedStorageFormat, _safety.FixtureRuntimeResourceError):
            return None
        paths[name] = (path, application_id, version)

    if tuple(existing) != tuple(_TASK_FORMATS)[: len(existing)]:
        return None
    if len(zero_length) > 1 or (
        zero_length and (zero_length[0] != existing[-1] or zero_length[0] == "configuration.sqlite")
    ):
        return None

    for name in _TASK_FORMATS:
        for suffix in _safety._COMPANIONS:
            companion = root / f"{name}{suffix}"
            try:
                info = companion.lstat()
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                return None
            if not stat.S_ISREG(info.st_mode) or not _safety._safe_mode(info, directory=False):
                return None
            identities[f"{name}{suffix}"] = _safety._identity(info)

    try:
        configuration_present = _validate_uninitialized_configuration(paths, spec)
        _require_empty_store(paths.get("execution.sqlite"), "write_receipts", "run_heads")
        _require_empty_store(paths.get("invocations.sqlite"), "invocations")
        _require_empty_store(paths.get("artifacts.sqlite"), "artifact_contents")
        if not configuration_present and len(paths) > 1:
            return None
    except FixturePreparationBusy:
        raise
    except (sqlite3.DatabaseError, StorageCorruptionError, UnsupportedStorageFormat, ValueError):
        return None

    for name in existing:
        try:
            current = (root / name).lstat()
        except (OSError, ValueError):
            return None
        if (
            _safety._identity(current) != identities[name]
            or not _safety._safe_mode(current, directory=False)
            or (name in zero_length and current.st_size != 0)
        ):
            return None
    try:
        current_root = root.lstat()
    except (OSError, ValueError):
        return None
    if _safety._identity(current_root) != identities["."]:
        return None
    return tuple(sorted(identities.items()))


def _validate_uninitialized_configuration(
    paths: dict[str, tuple[Path, int, int]], spec: FixtureTaskSpec
) -> bool:
    selected = paths.get("configuration.sqlite")
    if selected is None:
        return False
    path, application_id, version = selected
    connection = _open_readonly_store(path, application_id, version)
    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        validator = object.__new__(SQLiteConfigurationStore)
        validator._validate_existing_schema(connection, tables)
        project_rows = connection.execute(
            "SELECT project_id, revision, payload FROM project_revisions"
        ).fetchall()
        head_rows = connection.execute("SELECT project_id, revision FROM project_heads").fetchall()
        snapshot_rows = connection.execute(
            "SELECT project_id, snapshot_id, revision, payload FROM snapshots"
        ).fetchall()
        if (
            len(project_rows) != spec.project.config_revision
            or len(head_rows) != 1
            or len(snapshot_rows) != 1
        ):
            raise StorageCorruptionError("retained configuration is not the bound Task snapshot")
        projects = tuple(
            SQLiteConfigurationStore._decode_project(payload, project_id, revision)
            for project_id, revision, payload in project_rows
        )
        snapshot_project_id, snapshot_id, snapshot_revision, snapshot_payload = snapshot_rows[0]
        snapshot = SQLiteConfigurationStore._decode_snapshot(
            snapshot_payload, snapshot_project_id, snapshot_id, snapshot_revision
        )
        if (
            tuple(project.config_revision for project in projects)
            != tuple(range(1, spec.project.config_revision + 1))
            or any(project.project_id != spec.project.project_id for project in projects)
            or projects[-1] != spec.project
            or head_rows[0] != (spec.project.project_id, spec.project.config_revision)
            or snapshot != spec.snapshot
        ):
            raise StorageCorruptionError("retained configuration does not match the bound spec")
        return True
    finally:
        connection.close()


def _require_empty_store(selected: tuple[Path, int, int] | None, *tables: str) -> None:
    if selected is None:
        return
    path, application_id, version = selected
    connection = _open_readonly_store(path, application_id, version)
    try:
        objects = {
            (row[0], row[1])
            for row in connection.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
        }
        table_names = {name for kind, name in objects if kind == "table"}
        data_tables: tuple[str, ...]
        if path.name == "execution.sqlite":
            SQLiteExecutionStore._validate_schema(connection, table_names, objects)
            data_tables = ("write_receipts", "run_heads")
        elif path.name == "invocations.sqlite":
            SQLiteProviderInvocationStore._validate_schema(connection, table_names, objects)
            data_tables = ("invocations",)
        else:
            SQLiteArtifactContentStore._validate_schema(connection, table_names, objects)
            data_tables = ("artifact_contents",)
        if data_tables != tables:
            raise StorageCorruptionError("retained store table set is inconsistent")
        if any(connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in tables):
            raise StorageCorruptionError("execution facts exist without their Task record")
    finally:
        connection.close()


def _open_readonly_store(path: Path, application_id: int, version: int) -> sqlite3.Connection:
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.05)
        connection.execute("PRAGMA query_only=ON")
        if (
            connection.execute("PRAGMA application_id").fetchone()[0] != application_id
            or connection.execute("PRAGMA user_version").fetchone()[0] != version
            or connection.execute("PRAGMA quick_check").fetchone()[0] != "ok"
        ):
            raise UnsupportedStorageFormat("retained Task store is corrupt or unsupported")
        return connection
    except sqlite3.OperationalError as error:
        if any(token in str(error).lower() for token in ("locked", "busy", "timeout")):
            if connection is not None:
                connection.close()
            raise FixturePreparationBusy("retained Task store is busy") from error
        if connection is not None:
            connection.close()
        raise
    except Exception:
        if connection is not None:
            connection.close()
        raise


def classify_uninitialized_task_stores(
    root: Path, spec: FixtureTaskSpec
) -> tuple[tuple[str, tuple[int, int]], ...] | None:
    """Read-only public view of the initialization-prefix check used by the restart gate.

    Returns None unless the Task stores are a legitimate crash-during-initialization prefix
    (the shape the gate parks as UNRESOLVED); it needs no lease or lock, opens stores only
    read-only and never creates, repairs or writes a file. BUSY store reads raise
    FixturePreparationBusy. Behavior is that of the private check, unchanged.
    """
    return _task_stores_uninitialized(root, spec)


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
        _require_publication(
            spec, task, bundle, invocation, task_resources, current_task.storage_revision
        )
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
    task_revision: int,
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
        or (report in published and (declared != results or not set(results) <= set(published)))
    ):
        raise FixtureRestartConflict("retained published artifacts do not match the spec")
    for artifact, reference in zip(bundle.artifacts, published, strict=True):
        try:
            content = read_verified_artifact(reference, task_resources.runs, task_resources.content)
        except ArtifactHistoryError as error:
            raise FixtureRestartConflict("retained artifact cannot be verified") from error
        if reference == report:
            if validated:
                task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
                evaluation_receipt = task_resources.tasks.get_task_revision(
                    task_key, task_revision - 1
                )
                if evaluation_receipt is None:
                    raise FixtureRestartConflict(
                        "retained evaluation report has no preceding result Task revision"
                    )
                evaluation_task = evaluation_receipt.stored.task
                if (
                    evaluation_receipt.stored.current_run != spec.scope
                    or evaluation_receipt.stored.evaluation_plan_sha256
                    != spec.evaluation_plan.plan_sha256
                    or evaluation_task.result_artifact_refs != results
                    or evaluation_task.validation_artifact_refs
                    or immutable_task_inputs(evaluation_task) != immutable_task_inputs(task)
                ):
                    raise FixtureRestartConflict(
                        "retained evaluation report has no matching result Task revision"
                    )
            else:
                if declared != results:
                    raise FixtureRestartConflict(
                        "retained evaluation report has no complete result Task revision"
                    )
                evaluation_task = task
            _require_report(
                spec,
                evaluation_task,
                task_resources,
                artifact.media_type,
                artifact.created_at,
                content,
            )
        else:
            expected = outputs[artifact.artifact_id]
            if artifact != expected.record or content != expected.content:
                raise FixtureRestartConflict("retained result artifact does not match the spec")


def _require_report(
    spec: FixtureTaskSpec,
    task: TaskRecord,
    task_resources: FixtureTaskResources,
    media_type: object,
    created_at: object,
    content: bytes,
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
        or report.evaluated_at != spec.evaluated_at
    ):
        raise FixtureRestartConflict("retained evaluation report does not match the spec")
    try:
        recomputed = evaluate_fixture_task(
            task,
            spec.evaluation_plan,
            task_resources.runs,
            task_resources.content,
            evaluated_at=spec.evaluated_at,
            fixture_test_only=True,
        )
    except (EvaluationValidationError, ArtifactHistoryError) as error:
        raise FixtureRestartConflict(
            "retained evaluation report cannot be verified from published results"
        ) from error
    if report != recomputed:
        raise FixtureRestartConflict("retained evaluation report does not match verified results")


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
    "classify_uninitialized_task_stores",
]
