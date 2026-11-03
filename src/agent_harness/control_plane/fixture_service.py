"""Synchronous fixture application service over the accepted facades.

The service wraps only accepted components: the local configuration facade, the slice A authoring
builders, the e3a submission facade, the fixture owner controller and read-only store, preparation
and audit reads. It never runs the fixture graph and never writes Task, Run, invocation, intent or
observation records. Every method is synchronous; the HTTP layer offloads each call to a thread.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Final, Protocol

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts import (
    AgentInstructionOverride,
    ArtifactReference,
    ConfigurationSnapshot,
    ProjectDefinition,
    RoleInstructionOverride,
)
from agent_harness.contracts.common import OpaqueId
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.contracts.submission import FixtureSubmissionRequest
from agent_harness.control_plane.fixture_cancellations import (
    FixtureCancellationMismatch,
    FixtureCancellationService,
    FixtureCancellationServiceInvalidInput,
    FixtureCancellationSubmissionAbsent,
)
from agent_harness.control_plane.fixture_dispatch_binding import BoundFixtureDispatchIntent
from agent_harness.control_plane.fixture_observation_audit import (
    audit_fixture_dispatch_observation,
)
from agent_harness.control_plane.fixture_preparation import FixturePreparationBusy
from agent_harness.control_plane.fixture_root import (
    FIXTURE_RUNTIME_ID,
    provision_or_validate_fixture_root,
)
from agent_harness.control_plane.fixture_status import (
    CancellationFact,
    ObservationReport,
    ReadState,
    ReportSupport,
    SubmissionFacts,
    TaskReadState,
    TerminalState,
    project_owner_condition,
    project_submission_status,
)
from agent_harness.control_plane.fixture_submissions import (
    FixtureSubmissionService,
    FixtureSubmissionServiceError,
)
from agent_harness.control_plane.local_service import (
    LocalControlService,
    LocalControlServiceError,
)
from agent_harness.core import FixtureTaskSpec, decode_evaluation_report
from agent_harness.core.fixture_catalog import (
    FIXTURE_AGENT_ID,
    FIXTURE_ROLE_ID,
    FixtureAuthoringUnsupported,
    build_fixture_snapshot,
)
from agent_harness.core.fixture_preview import build_effective_context_preview
from agent_harness.core.fixture_scenario import FIXTURE_SCENARIOS, FixtureScenario
from agent_harness.core.fixture_spec_builder import build_fixture_task_spec
from agent_harness.runtime.fixture_owner import (
    FixtureOwnerCommandResult,
    FixtureOwnerController,
    FixtureOwnerError,
    FixtureOwnerInspection,
    FixtureOwnerInvalidInput,
)
from agent_harness.runtime.fixture_resources import (
    FixtureRuntimeResourceError,
    FixtureRuntimeResources,
)
from agent_harness.runtime.fixture_restart import classify_uninitialized_task_stores
from agent_harness.runtime.fixture_task_resources import (
    FixtureTaskResourceMissing,
    open_existing_fixture_task_resources,
)
from agent_harness.runtime.local import (
    LocalOwnerLockContended,
    LocalProcessObservationError,
    observe_process,
)
from agent_harness.state import read_verified_artifact
from agent_harness.state.dispatch import StoredFixtureDispatchIntent
from agent_harness.state.interfaces import (
    ProjectRevisionConflict,
    SnapshotConflict,
    StorageError,
    StorageUnavailable,
)
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.submissions import (
    FixtureSubmissionCursor,
    FixtureSubmissionSummary,
    StoredFixtureSubmission,
    SubmissionCatalogFull,
    SubmissionConflict,
)
from agent_harness.state.tasks import TaskKey

ACTOR_REF: Final = "operator.local"
WORKSPACE_REF: Final = "fixture-workspace"
PROJECT_TYPE: Final = "fixture"
MAX_PROJECT_REVISION: Final = 64
MAX_TEXT_CHARS: Final = 4000
MAX_GOAL_CHARS: Final = 2000
OWNER_LOCK_NAME: Final = "runtime-owner.lock"
RUNTIME_COMMAND_SECONDS: Final = 600
START_QUIET_SECONDS: Final = 15.0
SNAPSHOT_BACKDATE_SECONDS: Final = 10
LIST_LIMIT_DEFAULT: Final = 32
LIST_LIMIT_MAX: Final = 64
VERIFY_BUDGET_PER_LIST: Final = 16
RESULT_TEXT_LIMIT: Final = 4096
_PAGE: Final = 64
_ID = TypeAdapter(OpaqueId)
_CLIENT_ID_ENCODING: Final = "agent-harness-fixture-client-request-v1"
_ACTIVE_OWNER_STATES: Final = ("STARTING", "RUNNING", "STOPPING")


class ServiceError(Exception):
    """An error with a stable HTTP status, code and fixed message; never paths or tokens."""

    def __init__(
        self, status: int, code: str, message: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra or {}


def _busy() -> ServiceError:
    return ServiceError(503, "storage_busy", "storage is busy; retry shortly")


def _unavailable(message: str = "the requested state could not be read") -> ServiceError:
    return ServiceError(503, "storage_unavailable", message)


def _invalid(message: str) -> ServiceError:
    return ServiceError(422, "invalid_request", message)


def _validated_operation(function: Callable[..., Any]) -> Callable[..., Any]:
    """Pin fixed Runtime resources around one service operation."""

    @wraps(function)
    def guarded(self: FixtureApplicationService, *args: Any, **kwargs: Any) -> Any:
        self._validate_resources()
        result = function(self, *args, **kwargs)
        self._validate_resources()
        return result

    return guarded


def _validated_commit(function: Callable[..., Any]) -> Callable[..., Any]:
    """Like `_validated_operation` for a write whose result derives from what it committed.

    A failure before the commit propagates as a fixed error and nothing was recorded. Once the
    operation returned, its effect is durable, so a failed closing validation must not turn the
    committed result into a 503.
    """

    @wraps(function)
    def guarded(self: FixtureApplicationService, *args: Any, **kwargs: Any) -> Any:
        self._validate_resources()
        result = function(self, *args, **kwargs)
        try:
            self._validate_resources()
        except ServiceError:
            pass
        return result

    return guarded


class CancellationPort(Protocol):
    """Narrow view of the Task cancellation facade (slice F1) used by the cancel route."""

    def is_requested(self, submission_id: str) -> bool: ...

    def request(self, project_id: str, submission_id: str, actor_ref: str) -> bool: ...


class _CancellationFacadePort:
    """Adapt the accepted F1 facade to the narrow control-plane port."""

    def __init__(self, facade: FixtureCancellationService, resources: FixtureRuntimeResources):
        self._facade = facade
        self._resources = resources

    def is_requested(self, submission_id: str) -> bool:
        return self._facade.get_request(submission_id) is not None

    def request(self, project_id: str, submission_id: str, actor_ref: str) -> bool:
        stored = self._resources.submissions.get_submission(submission_id)
        if stored is None:
            raise FixtureCancellationSubmissionAbsent("submission is not in the catalog")
        if stored.request.scope.project_id != project_id:
            raise FixtureCancellationMismatch("submission Project does not match")
        return self._facade.request_cancellation(
            submission_id, stored.request.scope, actor_ref
        ).created


@dataclass(frozen=True)
class _RuntimeFacts:
    read: ReadState
    head: RuntimeControlHead | None
    process_status: str | None
    active_generation: int | None


@dataclass
class _TaskView:
    read: TaskReadState
    spec: FixtureTaskSpec | None = None
    task_state: str | None = None
    task_revision: int | None = None
    run_state: str | None = None
    run_revision: int | None = None
    invocation_phase: str | None = None
    failure: dict[str, Any] | None = None
    actions: dict[str, Any] | None = None
    closure_state: TerminalState | None = None
    result: dict[str, Any] | None = None
    evaluation: dict[str, Any] | None = None
    audit_index: int | None = None
    audit_support: ReportSupport | None = None
    audit_failed: bool = False


def derive_ids(client_request_id: str) -> tuple[str, str, str]:
    """Deterministic submission, Task and Run IDs for one client request ID."""
    digest = hashlib.sha256(
        f"{_CLIENT_ID_ENCODING}:{FIXTURE_RUNTIME_ID}:{client_request_id}".encode("ascii")
    ).hexdigest()[:32]
    return f"submission.{digest}", f"task.{digest}", f"run.{digest}"


def render_ascii_text(content: bytes, limit: int = RESULT_TEXT_LIMIT) -> tuple[str, bool]:
    """Bounded display text: non-ASCII and control bytes are escaped, never passed through."""
    truncated = len(content) > limit
    text = content[:limit].decode("ascii", errors="backslashreplace")
    safe = "".join(
        char if char in "\n\t" or 32 <= ord(char) < 127 else f"\\x{ord(char):02x}" for char in text
    )
    return safe, truncated


class FixtureApplicationService:
    """Projects, previews, fixture Task submission and truthful inspection, and Runtime control."""

    def __init__(
        self,
        root: Path,
        resources: FixtureRuntimeResources,
        controller: FixtureOwnerController,
        *,
        fixture_test_only: bool = False,
        enabled_scenarios: tuple[FixtureScenario, ...] = ("SUCCESS",),
        cancellations: CancellationPort | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if type(fixture_test_only) is not bool or fixture_test_only is not True:
            raise ValueError("fixture_test_only must be True")
        if any(item not in FIXTURE_SCENARIOS for item in enabled_scenarios):
            raise ValueError("enabled_scenarios holds an unknown scenario")
        self._root = root
        self._resources = resources
        self._controller = controller
        self._local = LocalControlService(root, FIXTURE_RUNTIME_ID)
        self._submit_facade = FixtureSubmissionService(
            root, FIXTURE_RUNTIME_ID, resources.configuration
        )
        self._enabled_scenarios = enabled_scenarios
        self._cancellations = cancellations
        self._clock = clock
        self._runtime_lock = threading.Lock()
        self._submit_lock = threading.Lock()
        self._task_lock = threading.Lock()
        self._summary_cache: dict[str, dict[str, Any]] = {}
        self._closure_cache: dict[str, TerminalState] = {}
        self._probe_quiet_until = 0.0

    @classmethod
    def provision(
        cls,
        root: Path,
        *,
        fixture_test_only: bool = False,
        enabled_scenarios: tuple[FixtureScenario, ...] = ("SUCCESS",),
        cancellations: CancellationPort | None = None,
    ) -> FixtureApplicationService:
        """Startup only: provision an absent root or validate an existing one, then open it."""
        if type(fixture_test_only) is not bool or fixture_test_only is not True:
            raise ValueError("fixture_test_only must be True")
        resources = provision_or_validate_fixture_root(root)
        cancellation_service = cancellations
        if cancellation_service is None:
            cancellation_service = _CancellationFacadePort(
                FixtureCancellationService(
                    resources.submissions,
                    resources.cancellations,
                    FIXTURE_RUNTIME_ID,
                    fixture_test_only=True,
                ),
                resources,
            )
        controller = FixtureOwnerController(root, FIXTURE_RUNTIME_ID, fixture_test_only=True)
        # The accepted controller creates its fixed owner lock file on first inspection; doing it
        # here keeps every later read-only request from creating a file.
        controller.inspect()
        return cls(
            root,
            resources,
            controller,
            fixture_test_only=True,
            enabled_scenarios=enabled_scenarios,
            cancellations=cancellation_service,
        )

    @property
    def enabled_scenarios(self) -> tuple[FixtureScenario, ...]:
        return self._enabled_scenarios

    def _validate_resources(self) -> None:
        try:
            self._resources.validate()
        except StorageUnavailable as error:
            raise _busy() from error
        except (FixtureRuntimeResourceError, StorageError, OSError, ValueError) as error:
            raise _unavailable("fixture Runtime resources are unavailable") from error

    # ------------------------------------------------------------------ projects

    @_validated_operation
    def list_projects(self) -> dict[str, Any]:
        try:
            projects = self._resources.configuration.list_projects()
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable() from error
        return {
            "projects": [
                {
                    "project_id": item.project_id,
                    "name": item.name,
                    "revision": item.config_revision,
                }
                for item in projects
            ]
        }

    @_validated_commit
    def create_project(
        self,
        *,
        name: str,
        instructions: str,
        project_role_instructions: str | None,
        agent_instructions: str | None,
        project_id: str | None,
    ) -> dict[str, Any]:
        identifier = project_id or f"project-{uuid.uuid4().hex[:16]}"
        project = self._build_project(
            identifier,
            1,
            name=name,
            instructions=instructions,
            project_role_instructions=project_role_instructions,
            agent_instructions=agent_instructions,
        )
        try:
            if self._local.get_latest_project(identifier) is not None:
                raise ServiceError(409, "project_exists", "a project with this ID already exists")
            self._local.save_project_revision(project, None)
        except ProjectRevisionConflict as error:
            raise ServiceError(
                409, "project_exists", "a project with this ID already exists"
            ) from error
        except StorageUnavailable as error:
            raise _busy() from error
        except (StorageError, LocalControlServiceError) as error:
            raise _unavailable() from error
        self._snapshot_after_commit(project)
        return self._project_view(project)

    @_validated_commit
    def revise_project(
        self,
        project_id: str,
        *,
        expected_revision: int,
        name: str,
        instructions: str,
        project_role_instructions: str | None,
        agent_instructions: str | None,
    ) -> dict[str, Any]:
        latest = self._latest_project(project_id)
        if latest.config_revision != expected_revision:
            raise ServiceError(
                409,
                "stale_revision",
                "the project was revised since the expected revision",
                {"current_revision": latest.config_revision},
            )
        if latest.config_revision >= MAX_PROJECT_REVISION:
            raise ServiceError(
                409,
                "revision_limit",
                f"a project can hold at most {MAX_PROJECT_REVISION} revisions",
                {"current_revision": latest.config_revision},
            )
        project = self._build_project(
            project_id,
            latest.config_revision + 1,
            name=name,
            instructions=instructions,
            project_role_instructions=project_role_instructions,
            agent_instructions=agent_instructions,
        )
        try:
            self._local.save_project_revision(project, expected_revision)
        except ProjectRevisionConflict as error:
            current = self._latest_project(project_id)
            raise ServiceError(
                409,
                "stale_revision",
                "the project was revised since the expected revision",
                {"current_revision": current.config_revision},
            ) from error
        except StorageUnavailable as error:
            raise _busy() from error
        except (StorageError, LocalControlServiceError) as error:
            raise _unavailable() from error
        self._snapshot_after_commit(project)
        return self._project_view(project)

    @_validated_operation
    def get_project(self, project_id: str) -> dict[str, Any]:
        return self._project_view(self._latest_project(project_id))

    @_validated_operation
    def get_project_revision(self, project_id: str, revision: int) -> dict[str, Any]:
        project = self._project_revision(project_id, revision)
        return self._project_view(project)

    @_validated_operation
    def preview(self, project_id: str, revision: int | None, goal: str) -> dict[str, Any]:
        project = (
            self._latest_project(project_id)
            if revision is None
            else self._project_revision(project_id, revision)
        )
        preview = build_effective_context_preview(project, task_goal=goal, fixture_test_only=True)
        return {
            "project_id": project.project_id,
            "revision": project.config_revision,
            "preview": preview.model_dump(mode="json"),
            "preflight_passed": preview.preflight.passed,
        }

    def _build_project(
        self,
        project_id: str,
        revision: int,
        *,
        name: str,
        instructions: str,
        project_role_instructions: str | None,
        agent_instructions: str | None,
    ) -> ProjectDefinition:
        try:
            return ProjectDefinition(
                project_id=project_id,
                config_revision=revision,
                name=name,
                workspace_ref=WORKSPACE_REF,
                project_type=PROJECT_TYPE,
                instructions=instructions,
                enabled_role_ids=(FIXTURE_ROLE_ID,),
                enabled_agent_ids=(FIXTURE_AGENT_ID,),
                role_instruction_overrides=(
                    ()
                    if not project_role_instructions
                    else (
                        RoleInstructionOverride(
                            role_id=FIXTURE_ROLE_ID, instructions=project_role_instructions
                        ),
                    )
                ),
                agent_instruction_overrides=(
                    ()
                    if agent_instructions is None
                    else (
                        AgentInstructionOverride(
                            agent_id=FIXTURE_AGENT_ID, instructions=agent_instructions
                        ),
                    )
                ),
            )
        except ValidationError as error:
            raise _invalid("the project definition is invalid") from error

    def _project_view(self, project: ProjectDefinition) -> dict[str, Any]:
        role = next(
            (
                item.instructions
                for item in project.role_instruction_overrides
                if item.role_id == FIXTURE_ROLE_ID
            ),
            None,
        )
        agent = next(
            (
                item.instructions
                for item in project.agent_instruction_overrides
                if item.agent_id == FIXTURE_AGENT_ID
            ),
            None,
        )
        return {
            "project_id": project.project_id,
            "revision": project.config_revision,
            "name": project.name,
            "instructions": project.instructions,
            "project_role_instructions": role,
            "agent_instructions": agent,
            "fixture_role_id": FIXTURE_ROLE_ID,
            "fixture_agent_id": FIXTURE_AGENT_ID,
            "test_only": True,
        }

    def _latest_project(self, project_id: str) -> ProjectDefinition:
        identifier = _valid_id(project_id)
        try:
            project = self._local.get_latest_project(identifier)
        except StorageUnavailable as error:
            raise _busy() from error
        except (StorageError, LocalControlServiceError) as error:
            raise _unavailable() from error
        if project is None:
            raise ServiceError(404, "project_not_found", "the project does not exist")
        return project

    def _project_revision(self, project_id: str, revision: int) -> ProjectDefinition:
        identifier = _valid_id(project_id)
        try:
            project = self._local.get_project_revision(identifier, revision)
        except StorageUnavailable as error:
            raise _busy() from error
        except (StorageError, LocalControlServiceError) as error:
            raise _unavailable() from error
        if project is None:
            raise ServiceError(404, "revision_not_found", "the project revision does not exist")
        return project

    def _ensure_snapshot(self, project: ProjectDefinition) -> ConfigurationSnapshot:
        """Return the stored catalog snapshot of one Project revision, saving it when absent.

        The snapshot is dated a few seconds in the past so a Task can be built from it at once:
        the spec builder requires the Task to follow its snapshot by whole seconds.
        """
        snapshot_id = f"snapshot.r{project.config_revision}"
        try:
            existing = self._local.get_snapshot(project.project_id, snapshot_id)
            if existing is None:
                created_at = self._clock() - timedelta(seconds=SNAPSHOT_BACKDATE_SECONDS)
                built = build_fixture_snapshot(
                    project,
                    snapshot_id=snapshot_id,
                    created_at=created_at,
                    fixture_test_only=True,
                )
                try:
                    self._local.save_snapshot(built)
                except SnapshotConflict:
                    pass
                existing = self._local.get_snapshot(project.project_id, snapshot_id)
        except FixtureAuthoringUnsupported as error:
            raise _invalid("the project cannot be built into a fixture snapshot") from error
        except StorageUnavailable as error:
            raise _busy() from error
        except (StorageError, LocalControlServiceError) as error:
            raise _unavailable() from error
        if existing is None or existing.project != project:
            raise _unavailable("the configuration snapshot is unavailable")
        return existing

    def _snapshot_after_commit(self, project: ProjectDefinition) -> None:
        """Save the new revision's snapshot; the revision is already committed.

        A failure leaves a revision without a snapshot, which the next submission saves lazily,
        so it must not turn the committed revision into an error response.
        """
        try:
            self._ensure_snapshot(project)
        except ServiceError:
            pass

    # --------------------------------------------------------------------- tasks

    @_validated_commit
    def submit_task(
        self,
        project_id: str,
        *,
        expected_revision: int,
        goal: str,
        scenario: str,
        client_request_id: str,
    ) -> tuple[bool, dict[str, Any]]:
        """Submit one fixture Task; returns (created, submission view)."""
        identifier = _valid_id(project_id)
        crid = _valid_id(client_request_id, "client_request_id is invalid")
        if scenario not in FIXTURE_SCENARIOS:
            raise _invalid("scenario is not a known fixture scenario")
        if scenario not in self._enabled_scenarios:
            raise ServiceError(
                422,
                "scenario_unavailable",
                "this fixture scenario is not enabled in this build",
            )
        submission_id, task_id, run_id = derive_ids(crid)
        with self._submit_lock:
            existing = self._read_submission(submission_id)
            if existing is not None:
                return False, self._replay(existing, identifier, expected_revision, goal, scenario)
            project = self._latest_project(identifier)
            if project.config_revision != expected_revision:
                raise ServiceError(
                    409,
                    "stale_revision",
                    "the project was revised since the expected revision",
                    {"current_revision": project.config_revision},
                )
            preview = build_effective_context_preview(
                project, task_goal=goal, fixture_test_only=True
            )
            failed = [
                {"check_id": check.check_id, "reason": check.reason}
                for check in preview.preflight.checks
                if check.status == "FAIL"
            ]
            if failed:
                raise ServiceError(
                    422,
                    "preflight_failed",
                    "the project configuration does not pass the fixture preflight",
                    {"failed_checks": failed},
                )
            snapshot = self._ensure_snapshot(project)
            now = self._clock()
            try:
                spec = build_fixture_task_spec(
                    project,
                    snapshot,
                    task_id=task_id,
                    run_id=run_id,
                    goal=goal,
                    scenario=scenario,
                    timestamp=now,
                    fixture_test_only=True,
                )
            except (FixtureAuthoringUnsupported, ValueError, ValidationError) as error:
                raise _invalid("the Task specification could not be built") from error
            canonical = json.dumps(
                spec.model_dump(mode="json", warnings=False),
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            try:
                request = FixtureSubmissionRequest(
                    test_only=True,
                    submission_id=submission_id,
                    runtime_id=FIXTURE_RUNTIME_ID,
                    actor_ref=ACTOR_REF,
                    requested_at=now,
                    scope=spec.scope,
                    spec_json=canonical,
                    spec_sha256=spec.digest,
                )
            except ValidationError as error:
                raise _invalid("the Task specification exceeds the submission limits") from error
            try:
                stored = self._submit_facade.submit(request)
            except SubmissionConflict:
                raced = self._read_submission(submission_id)
                if raced is None:
                    raise ServiceError(
                        409, "submission_conflict", "the submission identity is already occupied"
                    ) from None
                return False, self._replay(raced, identifier, expected_revision, goal, scenario)
            except SubmissionCatalogFull as error:
                raise ServiceError(
                    409, "catalog_full", "the submission catalog is at capacity"
                ) from error
            except StorageUnavailable as error:
                raise _busy() from error
            except (StorageError, FixtureSubmissionServiceError) as error:
                raise _unavailable("the submission could not be recorded") from error
            return True, self._submission_view(stored)

    def _replay(
        self,
        stored: StoredFixtureSubmission,
        project_id: str,
        expected_revision: int,
        goal: str,
        scenario: str,
    ) -> dict[str, Any]:
        summary = self._summary_of(stored)
        if (
            summary["project_id"] != project_id
            or summary["project_revision"] != expected_revision
            or summary["goal"] != goal
            or summary["scenario"] != scenario
        ):
            raise ServiceError(
                409,
                "client_request_conflict",
                "this client request ID was already used with a different request",
            )
        return self._submission_view(stored)

    def _read_submission(self, submission_id: str) -> StoredFixtureSubmission | None:
        try:
            return self._resources.submissions.get_submission(submission_id)
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable() from error

    def _summary_of(self, stored: StoredFixtureSubmission) -> dict[str, Any]:
        """Immutable submission facts from the canonical spec JSON; cached per submission."""
        submission_id = stored.request.submission_id
        cached = self._summary_cache.get(submission_id)
        if cached is not None:
            return cached
        spec = json.loads(stored.request.spec_json)
        scope = stored.request.scope
        summary: dict[str, Any] = {
            "submission_id": submission_id,
            "project_id": scope.project_id,
            "task_id": scope.task_id,
            "run_id": scope.run_id,
            "project_revision": spec["project"]["config_revision"],
            "goal": spec["task"]["goal"],
            "scenario": spec.get("fixture_scenario", "SUCCESS"),
            "requested_at": stored.request.requested_at.isoformat(),
            "sequence": stored.receipt.sequence,
        }
        self._summary_cache[submission_id] = summary
        return summary

    def _submission_view(self, stored: StoredFixtureSubmission) -> dict[str, Any]:
        return dict(self._summary_of(stored))

    @_validated_operation
    def list_tasks(
        self, project_id: str, *, limit: int = LIST_LIMIT_DEFAULT, before_sequence: int | None
    ) -> dict[str, Any]:
        identifier = _valid_id(project_id)
        self._latest_project(identifier)
        if type(limit) is not int or not 1 <= limit <= LIST_LIMIT_MAX:
            raise _invalid(f"limit must be an integer from 1 through {LIST_LIMIT_MAX}")
        summaries = self._catalog_summaries(identifier)
        if before_sequence is not None:
            summaries = [item for item in summaries if item.receipt.sequence < before_sequence]
        summaries.sort(key=lambda item: item.receipt.sequence, reverse=True)
        page = summaries[:limit]
        runtime = self._runtime_facts()
        budget = [VERIFY_BUDGET_PER_LIST]
        rows = [self._row(item, runtime, budget) for item in page]
        next_before = page[-1].receipt.sequence if len(summaries) > limit and page else None
        return {
            "project_id": identifier,
            "tasks": rows,
            "next_before_sequence": next_before,
            "runtime_read": runtime.read,
        }

    def _catalog_summaries(self, project_id: str) -> list[FixtureSubmissionSummary]:
        selected: list[FixtureSubmissionSummary] = []
        cursor: FixtureSubmissionCursor | None = None
        try:
            for _ in range(1024 // _PAGE + 1):
                page = self._resources.submissions.list_submissions(limit=_PAGE, cursor=cursor)
                selected.extend(
                    item for item in page.summaries if item.receipt.scope.project_id == project_id
                )
                if page.next_cursor is None:
                    return selected
                cursor = page.next_cursor
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable() from error
        raise _unavailable("the submission catalog could not be listed completely")

    def _row(
        self, summary: FixtureSubmissionSummary, runtime: _RuntimeFacts, budget: list[int]
    ) -> dict[str, Any]:
        submission_id = summary.receipt.submission_id
        stored = self._read_submission(submission_id)
        if stored is None:
            raise _unavailable("a cataloged submission could not be read")
        view = self._summary_of(stored)
        facts, reports, intent = self._cheap_facts(submission_id, runtime)
        task = _TaskView("NOT_READ")
        closure = self._closure_cache.get(submission_id)
        if closure is not None:
            task = _TaskView("OK", closure_state=closure)
        elif intent is not None and self._needs_verification(facts, reports):
            if budget[0] > 0:
                budget[0] -= 1
                task = self._read_task(stored, intent, reports, detail=False)
                if task.closure_state is not None:
                    self._closure_cache[submission_id] = task.closure_state
        projection = project_submission_status(
            _with_task(facts, task.read, task.closure_state, reports)
        )
        return {
            **view,
            "status": projection.status,
            "status_basis": projection.basis,
            "verified": projection.verified,
            "cancellation": projection.cancellation,
            "reports": [_report_view(item) for item in reports],
        }

    def _needs_verification(
        self, facts: SubmissionFacts, reports: tuple[ObservationReport, ...]
    ) -> bool:
        if facts.intent_generation is None:
            return False
        if any(item.claimed_status == "CLOSED" for item in reports):
            return True
        return facts.intent_generation != facts.active_generation

    @_validated_operation
    def get_task(self, project_id: str, submission_id: str) -> dict[str, Any]:
        identifier = _valid_id(project_id)
        sid = _valid_id(submission_id, "submission_id is invalid")
        stored = self._read_submission(sid)
        if stored is None or stored.request.scope.project_id != identifier:
            raise ServiceError(404, "task_not_found", "the task does not exist in this project")
        view = self._summary_of(stored)
        runtime = self._runtime_facts()
        facts, reports, intent = self._cheap_facts(sid, runtime)
        task = _TaskView("NOT_READ")
        if intent is not None:
            task = self._read_task(stored, intent, reports, detail=True)
            if task.closure_state is not None:
                self._closure_cache[sid] = task.closure_state
        audited = tuple(
            ObservationReport(
                claimed_status=item.claimed_status,
                claimed_task_state=item.claimed_task_state,
                audited_support=task.audit_support if index == task.audit_index else None,
                audit_failed=task.audit_failed and index == task.audit_index,
            )
            for index, item in enumerate(reports)
        )
        projection = project_submission_status(
            _with_task(facts, task.read, task.closure_state, audited)
        )
        spec = FixtureTaskSpec.model_validate_json(stored.request.spec_json)
        return {
            "submission": view,
            "status": {
                "status": projection.status,
                "basis": projection.basis,
                "verified": projection.verified,
                "cancellation": projection.cancellation,
                "cancellation_read": facts.cancellation,
            },
            "spec": {
                "goal": spec.task.goal,
                "scenario": spec.fixture_scenario,
                "project_revision": spec.project.config_revision,
                "snapshot_id": spec.snapshot.snapshot_id,
                "task_id": spec.task.task_id,
                "run_id": spec.run.run.scope.run_id,
                "spec_sha256": spec.digest,
                "acceptance_criteria": list(spec.task.acceptance_criteria),
            },
            "dispatch": {
                "intent": None
                if intent is None
                else {
                    "intent_id": intent.intent.intent_id,
                    "owner_generation": intent.intent.owner_identity.generation,
                    "requested_at": intent.intent.requested_at.isoformat(),
                },
                "reports": [_report_view(item) for item in audited],
                "reports_note": (
                    "Observation reports are caller claims; only an audited report or a "
                    "journal-verified Task closure supports a stronger status."
                ),
            },
            "task": {
                "read": task.read,
                "task_state": task.task_state,
                "task_storage_revision": task.task_revision,
                "run_state": task.run_state,
                "run_storage_revision": task.run_revision,
                "invocation_phase": task.invocation_phase,
            },
            "failure": task.failure or {"read": "UNVERIFIED", "verified": False},
            "actions": task.actions or {"read": "UNVERIFIED", "verified": False, "items": []},
            "result": task.result,
            "evaluation": task.evaluation,
        }

    def cancel_task(
        self, project_id: str, submission_id: str
    ) -> tuple[bool, dict[str, Any] | None]:
        self._validate_resources()
        if self._cancellations is None:
            raise ServiceError(
                501, "cancellation_unavailable", "task cancellation is not available in this build"
            )
        identifier = _valid_id(project_id)
        sid = _valid_id(submission_id, "submission_id is invalid")
        stored = self._read_submission(sid)
        if stored is None or stored.request.scope.project_id != identifier:
            raise ServiceError(404, "task_not_found", "the task does not exist in this project")
        try:
            created = self._cancellations.request(identifier, sid, ACTOR_REF)
        except (FixtureCancellationSubmissionAbsent, FixtureCancellationMismatch) as error:
            raise ServiceError(
                404, "task_not_found", "the task does not exist in this project"
            ) from error
        except FixtureCancellationServiceInvalidInput as error:
            raise _invalid("the cancellation request is invalid") from error
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable("the cancellation could not be recorded") from error
        # The request is committed. A failed closing validation or follow-up read must not be
        # reported as a failed cancellation; the caller sees the commit with the status unread.
        try:
            self._validate_resources()
            detail = self.get_task(identifier, sid)
        except Exception:
            return created, None
        return created, detail

    # ---------------------------------------------------------------- fact reads

    def _runtime_facts(self) -> _RuntimeFacts:
        try:
            head = self._resources.control.get_head()
        except StorageUnavailable:
            return _RuntimeFacts("BUSY", None, None, None)
        except StorageError:
            return _RuntimeFacts("UNKNOWN", None, None, None)
        owner = head.owner
        if owner is None or owner.state not in _ACTIVE_OWNER_STATES:
            return _RuntimeFacts("OK", head, None, None)
        try:
            process = observe_process(owner.process).status
        except LocalProcessObservationError:
            return _RuntimeFacts("UNKNOWN", head, "UNKNOWN", None)
        if process == "UNKNOWN":
            return _RuntimeFacts("UNKNOWN", head, process, None)
        active = owner.identity.generation if process == "MATCH" else None
        return _RuntimeFacts("OK", head, process, active)

    def _cheap_facts(
        self, submission_id: str, runtime: _RuntimeFacts
    ) -> tuple[SubmissionFacts, tuple[ObservationReport, ...], StoredFixtureDispatchIntent | None]:
        # Read order is load-bearing: cancellation, then Runtime, then intent. A request
        # committed after an owner's pre-mint check can still see an intent minted by that owner
        # (see docs/FIXTURE_CANCELLATION.md). Every such owner is claimed before its check, so
        # it is visible in a Runtime read that follows the cancellation read. A shared
        # list-level Runtime read is therefore replaced by a fresh one for a requested row.
        cancellation = self._cancellation_fact(submission_id)
        if cancellation == "REQUESTED":
            runtime = self._runtime_facts()
        intent: StoredFixtureDispatchIntent | None = None
        intent_read: ReadState = "OK"
        try:
            intent = self._resources.intents.get_submission_intent(submission_id)
        except StorageUnavailable:
            intent_read = "BUSY"
        except StorageError:
            intent_read = "UNKNOWN"
        reports: tuple[ObservationReport, ...] = ()
        reports_read: ReadState = "OK"
        if intent is not None:
            try:
                page = self._resources.observations.list_observations(
                    intent_id=intent.intent.intent_id, limit=_PAGE
                )
                reports = tuple(
                    ObservationReport(
                        claimed_status=item.runner_observation.status,
                        claimed_task_state=item.runner_observation.task_state,
                    )
                    for item in page.summaries
                )
            except StorageUnavailable:
                reports_read = "BUSY"
            except StorageError:
                reports_read = "UNKNOWN"
        facts = SubmissionFacts(
            intent=intent_read,
            intent_generation=None if intent is None else intent.intent.owner_identity.generation,
            runtime=runtime.read,
            active_generation=runtime.active_generation,
            cancellation=cancellation,
            reports=reports,
            reports_read=reports_read,
            task="NOT_READ",
            closure_state=None,
        )
        return facts, reports, intent

    def _cancellation_fact(self, submission_id: str) -> CancellationFact:
        if self._cancellations is None:
            return "UNAVAILABLE"
        try:
            return "REQUESTED" if self._cancellations.is_requested(submission_id) else "NONE"
        except StorageUnavailable:
            return "BUSY"
        except (FixtureCancellationServiceInvalidInput, StorageError):
            return "UNKNOWN"

    def _read_task(
        self,
        stored: StoredFixtureSubmission,
        intent: StoredFixtureDispatchIntent,
        reports: tuple[ObservationReport, ...],
        *,
        detail: bool,
    ) -> _TaskView:
        """Read Task facts through the per-Task lease; the lease is held only for the read.

        Callers invoke this only for a retained submission with an intent. Existing-only
        preparation validates the persisted binding and acquires only existing lock files.
        """
        try:
            with self._task_lock:
                with self._resources.preparer.read_existing(stored) as prepared:
                    return self._collect_task(prepared, intent, reports, detail=detail)
        except (FixturePreparationBusy, LocalOwnerLockContended, StorageUnavailable):
            return _TaskView("BUSY")
        except Exception:
            return _TaskView("UNKNOWN")

    def _collect_task(
        self,
        prepared: Any,
        intent: StoredFixtureDispatchIntent,
        reports: tuple[ObservationReport, ...],
        *,
        detail: bool,
    ) -> _TaskView:
        spec: FixtureTaskSpec = prepared.spec
        view = _TaskView("OK", spec=spec)
        directory: Path = prepared.state_directory
        try:
            tasks_size: int | None = (directory / "tasks.sqlite").lstat().st_size
        except FileNotFoundError:
            tasks_size = None
        except (OSError, ValueError):
            return _TaskView("UNKNOWN", spec=spec)
        if tasks_size is None or tasks_size == 0:
            # No Task database can hold a closure. Only a shape the restart gate itself parks as
            # UNRESOLVED (a crash during store initialization) reads as no Task facts; the check
            # is read-only. A zero-length Task database is never opened here.
            if classify_uninitialized_task_stores(directory, spec) is not None:
                return view
            if tasks_size == 0:
                return _TaskView("UNKNOWN", spec=spec)
        try:
            resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
        except FixtureTaskResourceMissing:
            names = (
                "execution.sqlite",
                "invocations.sqlite",
                "artifacts.sqlite",
                "tasks.sqlite",
            )
            if any(os.path.lexists(prepared.state_directory / name) for name in names):
                return _TaskView("UNKNOWN", spec=spec)
            return view
        scope = spec.run.run.scope
        key = TaskKey(project_id=scope.project_id, task_id=scope.task_id)
        stored_task = resources.tasks.get_task(key)
        if stored_task is None:
            return view
        view.task_state = stored_task.task.state
        view.task_revision = stored_task.storage_revision
        run = resources.runs.get_run_bundle(scope)
        if run is not None:
            view.run_state = run.bundle.run.state
            view.run_revision = run.storage_revision
        invocation = resources.invocations.get_invocation_for_attempt(
            scope, spec.run.attempts[0].attempt_id
        )
        if invocation is not None:
            view.invocation_phase = invocation.phase
        closure = stored_task.closure
        if closure is not None and stored_task.task.state in ("COMPLETED", "FAILED", "CANCELLED"):
            # Task reads validate every stored closure against the Run history, the retained
            # invocation receipt and the byte-verified evaluation report before returning it.
            view.closure_state = stored_task.task.state
            if detail:
                self._collect_artifacts(view, stored_task, resources)
                self._collect_causes(view, run, invocation)
        if detail and reports:
            self._audit_latest(view, prepared, intent, resources, len(reports))
        return view

    def _collect_causes(self, view: _TaskView, run: Any, invocation: Any) -> None:
        """Receipt outcome and per-action states of a journal-verified closed Task.

        Both come from the Run and invocation records that the closure read has just validated
        against each other, so they are reported only for a verified closure. Without one they
        stay absent and read as unverified; nothing is derived or guessed.
        """
        try:
            if invocation is None or invocation.receipt is None:
                view.failure = {"read": "UNAVAILABLE", "verified": False}
            else:
                result = invocation.receipt.response.exchange.result
                error = result.error
                message = None
                if error is not None:
                    message, _truncated = render_ascii_text(error.message.encode("utf-8"), 256)
                view.failure = {
                    "read": "OK",
                    "verified": True,
                    "outcome": result.outcome,
                    "error_kind": None if error is None else error.kind,
                    "error_message": message,
                    "effects": result.effects,
                    "started": result.started_at is not None,
                }
        except Exception:
            view.failure = {"read": "UNAVAILABLE", "verified": False}
        try:
            if run is None:
                view.actions = {"read": "UNAVAILABLE", "verified": False, "items": []}
            else:
                view.actions = {
                    "read": "OK",
                    "verified": True,
                    "items": [
                        {
                            "action_id": item.intent.action_id,
                            "operation": item.intent.operation,
                            "target": item.intent.target,
                            "state": item.outcome,
                        }
                        for item in run.bundle.actions
                    ],
                }
        except Exception:
            view.actions = {"read": "UNAVAILABLE", "verified": False, "items": []}

    def _collect_artifacts(self, view: _TaskView, stored_task: Any, resources: Any) -> None:
        refs = stored_task.task.result_artifact_refs
        if refs:
            try:
                content = read_verified_artifact(refs[0], resources.runs, resources.content)
                text, truncated = render_ascii_text(content)
                view.result = {
                    "artifact_id": refs[0].artifact_id,
                    "byte_count": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "text": text,
                    "truncated": truncated,
                    "verified": True,
                }
            except Exception:
                view.result = {"verified": False, "message": "the result artifact is unavailable"}
        evaluation = stored_task.closure.evaluation
        if evaluation is not None:
            try:
                reference: ArtifactReference = evaluation.report_ref
                content = read_verified_artifact(reference, resources.runs, resources.content)
                report = decode_evaluation_report(content)
                view.evaluation = {
                    "outcome": report.outcome,
                    "evaluator_id": report.evaluator_id,
                    "plan_sha256": report.plan_sha256,
                    "report_sha256": evaluation.report_sha256,
                    "criteria": [
                        {
                            "criterion_index": item.expectation.criterion_index,
                            "passed": item.passed,
                            "expected_sha256": item.expectation.expected_sha256,
                            "actual_sha256": item.actual_sha256,
                            "expected_byte_count": item.expectation.expected_byte_count,
                            "actual_byte_count": item.actual_byte_count,
                        }
                        for item in report.results
                    ],
                    "verified": True,
                }
            except Exception:
                view.evaluation = {
                    "verified": False,
                    "message": "the evaluation report is unavailable",
                }

    def _audit_latest(
        self,
        view: _TaskView,
        prepared: Any,
        intent: StoredFixtureDispatchIntent,
        resources: Any,
        count: int,
    ) -> None:
        view.audit_index = count - 1
        try:
            page = self._resources.observations.list_observations(
                intent_id=intent.intent.intent_id, limit=_PAGE
            )
            latest = page.summaries[-1]
            history = self._resources.control.get_history_at(
                intent.intent.control_revision,
                owner_generation=intent.intent.owner_identity.generation,
                command_id=intent.intent.start_command_id,
            )
            if history is None:
                view.audit_failed = True
                return
            bound = BoundFixtureDispatchIntent(self._resources.binder, intent, prepared, history)
            audit = audit_fixture_dispatch_observation(
                bound,
                latest.receipt.observation_id,
                observations=self._resources.observations,
                control=self._resources.control,
                tasks=resources.tasks,
                runs=resources.runs,
                invocations=resources.invocations,
                fixture_test_only=True,
            )
            view.audit_support = audit.support
        except Exception:
            view.audit_failed = True

    # ------------------------------------------------------------------- runtime

    @_validated_operation
    def runtime_status(self) -> dict[str, Any]:
        try:
            head = self._resources.control.get_head()
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable() from error
        pending_start = head.start_command is not None and head.start_command.outcome == "PENDING"
        if pending_start or time.monotonic() < self._probe_quiet_until:
            # The owner candidate takes the fixed owner lock once; a status probe holding it at
            # that instant would make the candidate exit, so no probe runs while a START that
            # this service issued may still be launching.
            return self._runtime_view(head, None, "NOT_PROBED", None)
        if not os.path.lexists(self._root / OWNER_LOCK_NAME):
            # Inspection would create the fixed owner lock file; a read never creates a file.
            return self._runtime_view(head, None, "MISSING", None)
        try:
            inspection = self._controller.inspect()
        except (FixtureOwnerError, FixtureRuntimeResourceError) as error:
            raise _unavailable("the Runtime could not be inspected") from error
        except StorageUnavailable as error:
            raise _busy() from error
        except StorageError as error:
            raise _unavailable() from error
        return self._runtime_from_inspection(inspection)

    def _runtime_from_inspection(self, inspection: FixtureOwnerInspection) -> dict[str, Any]:
        process = None if inspection.process is None else inspection.process.status
        return self._runtime_view(
            inspection.head, process, inspection.lock_status, inspection.observed_at
        )

    def _runtime_view(
        self,
        head: RuntimeControlHead,
        process: str | None,
        lock: str,
        observed_at: datetime | None,
    ) -> dict[str, Any]:
        owner = head.owner
        condition = project_owner_condition(None if owner is None else owner.state, process, lock)
        return {
            "runtime_id": head.runtime_id,
            "state": "NOT_STARTED" if owner is None else owner.state,
            "owner_condition": condition,
            "recovery_available": condition == "LOST",
            "generation": None if owner is None else owner.identity.generation,
            "last_generation": head.last_generation,
            "process": process,
            "lock": lock,
            "recovery_only": head.recovery_only,
            "start_command": _command_view(head.start_command),
            "stop_command": _command_view(head.stop_command),
            "observed_at": (observed_at or self._clock()).isoformat(),
        }

    @_validated_commit
    def runtime_start(self) -> tuple[int, dict[str, Any]]:
        return self._runtime_command("START")

    @_validated_commit
    def runtime_stop(self) -> tuple[int, dict[str, Any]]:
        return self._runtime_command("STOP")

    def _runtime_command(self, operation: str) -> tuple[int, dict[str, Any]]:
        with self._runtime_lock:
            try:
                head = self._resources.control.get_head()
            except StorageUnavailable as error:
                raise _busy() from error
            except StorageError as error:
                raise _unavailable() from error
            if operation == "STOP":
                if head.owner is None:
                    raise ServiceError(409, "runtime_not_started", "the Runtime was never started")
                target = head.owner.identity.generation
            else:
                target = head.last_generation
            now = self._clock()
            command = RuntimeCommand(
                command_id=f"command.{uuid.uuid4().hex}",
                runtime_id=FIXTURE_RUNTIME_ID,
                actor_ref=ACTOR_REF,
                operation=operation,  # type: ignore[arg-type]
                target_generation=target,
                requested_at=now,
                deadline=now + timedelta(seconds=RUNTIME_COMMAND_SECONDS),
            )
            try:
                if operation == "START":
                    self._probe_quiet_until = time.monotonic() + START_QUIET_SECONDS
                    result = self._controller.start(command)
                else:
                    result = self._controller.stop(command)
            except FixtureOwnerInvalidInput as error:
                raise ServiceError(
                    503,
                    "runtime_unavailable",
                    "the Runtime cannot be started in this environment",
                ) from error
            except (FixtureOwnerError, FixtureRuntimeResourceError) as error:
                raise ServiceError(
                    503, "runtime_control_busy", "Runtime control did not complete in time"
                ) from error
            except StorageUnavailable as error:
                raise _busy() from error
            except StorageError as error:
                raise _unavailable() from error
        if operation == "START" and result.command.outcome == "SUCCEEDED":
            self._probe_quiet_until = 0.0
        return self._command_response(result)

    def _command_response(self, result: FixtureOwnerCommandResult) -> tuple[int, dict[str, Any]]:
        record = result.command
        body = {
            "command_id": record.command.command_id,
            "operation": record.command.operation,
            "outcome": record.outcome,
            "reason": record.reason,
            "wait_status": result.wait_status,
            "runtime": self._runtime_from_inspection(result.inspection),
        }
        if record.outcome == "SUCCEEDED":
            return 200, body
        if record.outcome == "PENDING":
            return 202, body
        return 409, body


def _valid_id(value: object, message: str = "the identifier is invalid") -> str:
    try:
        return _ID.validate_python(value, strict=True)
    except (ValidationError, TypeError) as error:
        raise _invalid(message) from error


def _command_view(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "command_id": record.command.command_id,
        "operation": record.command.operation,
        "outcome": record.outcome,
    }


def _report_view(report: ObservationReport) -> dict[str, Any]:
    return {
        "label": "caller report",
        "claimed_status": report.claimed_status,
        "claimed_task_state": report.claimed_task_state,
        "audited_support": report.audited_support,
        "audit_failed": report.audit_failed,
    }


def _with_task(
    facts: SubmissionFacts,
    task: TaskReadState,
    closure: TerminalState | None,
    reports: tuple[ObservationReport, ...],
) -> SubmissionFacts:
    return SubmissionFacts(
        intent=facts.intent,
        intent_generation=facts.intent_generation,
        runtime=facts.runtime,
        active_generation=facts.active_generation,
        cancellation=facts.cancellation,
        reports=reports,
        reports_read=facts.reports_read,
        task=task,
        closure_state=closure,
    )


__all__ = [
    "ACTOR_REF",
    "CancellationPort",
    "FixtureApplicationService",
    "ServiceError",
    "derive_ids",
    "render_ascii_text",
]
