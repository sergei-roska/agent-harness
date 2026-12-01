"""Product Task submission, bounded reads, and verified artifact API.

This router is separate from the fixture API. It requires an explicitly composed Product service
and leaves submission delivery in the Product Runtime owner loop. Its read endpoints use exact
Task-scoped journal and artifact references without exposing storage locators.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import heapq
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Protocol, cast

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from starlette.concurrency import run_in_threadpool

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    DisplayTitle,
    NonBlankText,
    OpaqueId,
    PositiveRevision,
)
from agent_harness.contracts.configuration import ConfigurationSnapshot, ProjectDefinition
from agent_harness.contracts.evaluation import ProductChangeReport, decode_change_report
from agent_harness.contracts.execution import (
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    GitCommitId,
    ReconciliationReason,
    RunScope,
    Sha256Digest,
)
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.contracts.product_task_cancellation import ProductTaskCancellationRequest
from agent_harness.contracts.product_task_resume import ProductTaskResumeRequest
from agent_harness.contracts.runtime import RuntimeCommand
from agent_harness.control_plane.codex_profile_commands import (
    VerifierFactory,
    make_verifier_factory,
)
from agent_harness.control_plane.codex_profile_operations import (
    CodexLoginPort,
    CodexProfileOperationRefused,
    CodexProfileOperations,
    TerminalCommandLoginPort,
)
from agent_harness.core.drupal_rollout import DrupalRolloutReview
from agent_harness.core.product_runner_types import (
    RunnerBlocked,
    RunnerBusy,
    RunnerConflict,
    RunnerRefused,
)
from agent_harness.core.product_snapshot import (
    PRODUCT_WORKSPACE_REF,
    ProductSnapshotError,
    require_product_snapshot,
)
from agent_harness.core.task_closure import TaskClosureConflict, TaskClosureIneligible
from agent_harness.state.artifacts import ArtifactContentStore, read_verified_artifact
from agent_harness.state.execution import StoredExecutionBundle
from agent_harness.state.interfaces import StorageError, StorageUnavailable
from agent_harness.state.product_catalog import ProductCatalog, SnapshotProvenance
from agent_harness.state.product_submissions import (
    ProductSubmissionConflict,
    ProductSubmissionInvalidInput,
    ProductSubmissionStoreFull,
    StoredProductSubmission,
)
from agent_harness.state.product_task_cancellations import (
    ProductTaskCancellationConflict,
    ProductTaskCancellationInvalidInput,
    ProductTaskCancellationStore,
    ProductTaskCancellationStoreFull,
    StoredProductTaskCancellation,
)
from agent_harness.state.product_task_resumes import (
    ProductTaskResumeConflict,
    ProductTaskResumeInvalidInput,
    ProductTaskResumeStoreFull,
    StoredProductTaskResumeRequest,
)
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.tasks import (
    StoredTaskRecord,
    TaskKey,
    TaskPage,
    TaskPageCursor,
    TaskReviewDecision,
    immutable_task_inputs,
)

_API_PREFIX = "/api/v1"

_ID = TypeAdapter(OpaqueId)
_REVISION = TypeAdapter(PositiveRevision)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CURSOR_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,512}$")
_MIME_TYPE = re.compile(r"^[A-Za-z0-9!#$%&'+.^_`|~-]{1,64}/[A-Za-z0-9!#$%&'+.^_`|~-]{1,64}$")
_MAX_TASK_PAGE_SIZE = 128
_MAX_TASK_ARTIFACTS = 128
_MAX_CHANGE_REPORT_BYTES = 1_048_576
_DEFAULT_TASK_PAGE_SIZE = 50
_LOCAL_OPERATOR_ID = "operator.local"


class ProductTaskApiError(Exception):
    """A sanitized Product API error with a stable local response."""

    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


class _ProductRuntimeHeadReader(Protocol):
    """Read-only access to the existing Product Runtime control head."""

    def get_head(self) -> RuntimeControlHead: ...


class _ProductRuntimeCommandController(Protocol):
    def start(self, command: RuntimeCommand) -> Any: ...

    def stop(self, command: RuntimeCommand) -> Any: ...


ProductRuntimeControllerFactory = Callable[
    [Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"]],
    _ProductRuntimeCommandController,
]


class ProductTaskSnapshotSelector(Protocol):
    """Server-owned selection of one pre-existing snapshot for an exact Project revision."""

    def select_snapshot(self, project_id: str, project_revision: int) -> str | None: ...


@dataclass(frozen=True, slots=True)
class ProductTaskSnapshotBinding:
    """One operator-configured existing snapshot for the selected Project revision."""

    project_id: str
    project_revision: int
    snapshot_id: str

    def __post_init__(self) -> None:
        try:
            _ID.validate_python(self.project_id, strict=True)
            _REVISION.validate_python(self.project_revision, strict=True)
            _ID.validate_python(self.snapshot_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ValueError("Product snapshot binding is invalid") from error


class PinnedProductTaskSnapshotSelector:
    """Immutable, server-owned snapshot selection for the lifetime of one API process."""

    def __init__(self, bindings: Sequence[ProductTaskSnapshotBinding]) -> None:
        if not isinstance(bindings, (tuple, list)) or not 1 <= len(bindings) <= 16:
            raise ValueError("Product snapshot bindings must contain 1 to 16 entries")
        by_revision: dict[tuple[str, int], str] = {}
        project_ids: set[str] = set()
        for binding in bindings:
            if not isinstance(binding, ProductTaskSnapshotBinding):
                raise ValueError("Product snapshot binding is invalid")
            if binding.project_id in project_ids:
                raise ValueError("each Product Project can have one snapshot binding")
            project_ids.add(binding.project_id)
            by_revision[(binding.project_id, binding.project_revision)] = binding.snapshot_id
        self._by_revision = MappingProxyType(by_revision)
        self._bindings = tuple(bindings)
        self.project_ids = frozenset(project_ids)

    @property
    def bindings(self) -> tuple[ProductTaskSnapshotBinding, ...]:
        return self._bindings

    def select_snapshot(self, project_id: str, project_revision: int) -> str | None:
        return self._by_revision.get((project_id, project_revision))


class _ProductTaskReviewRunner(Protocol):
    async def record_review(
        self,
        key: TaskKey,
        *,
        decision: Literal["APPROVED", "REJECTED"],
        actor_id: str,
        expected_result_artifact_id: str,
        expected_result_artifact_sha256: str,
    ) -> Any: ...


class _ProductTaskProjectBinding(Protocol):
    @property
    def project_id(self) -> str: ...

    @property
    def role_id(self) -> str: ...

    @property
    def runner(self) -> Any: ...


class _ProductTaskConfiguration(Protocol):
    def get_latest_project(self, project_id: str) -> ProjectDefinition | None: ...

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None: ...

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None: ...


class _ProductTaskCatalog(Protocol):
    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None: ...

    def verify_provenance(self, provenance: SnapshotProvenance) -> None: ...


class _ProductTaskSubmissionStore(Protocol):
    def get_by_request(
        self, project_id: str, client_request_id: str
    ) -> StoredProductSubmission | None: ...

    def register(self, request_json: bytes, snapshot_id: str) -> StoredProductSubmission: ...


class _ProductTaskResumeStore(Protocol):
    def register(self, request_json: bytes) -> StoredProductTaskResumeRequest: ...


class _ProductTaskStore(Protocol):
    def get_task(self, key: TaskKey) -> StoredTaskRecord | None: ...

    def list_project_tasks(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskPage: ...


class _ProductTaskExecutionStore(Protocol):
    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None: ...

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None: ...


class _ProductTaskArtifactContentStore(Protocol):
    def read_artifact(self, record: ArtifactRecord) -> bytes | None: ...


class _ProductTaskApiResources(Protocol):
    @property
    def configuration(self) -> _ProductTaskConfiguration: ...

    @property
    def catalog(self) -> _ProductTaskCatalog: ...

    @property
    def submissions(self) -> _ProductTaskSubmissionStore: ...

    @property
    def task_resumes(self) -> _ProductTaskResumeStore: ...

    @property
    def task_cancellations(self) -> ProductTaskCancellationStore: ...

    @property
    def tasks(self) -> _ProductTaskStore: ...

    @property
    def execution(self) -> _ProductTaskExecutionStore: ...

    @property
    def artifacts(self) -> _ProductTaskArtifactContentStore: ...

    @property
    def bindings(self) -> Sequence[_ProductTaskProjectBinding]: ...

    def validate(self) -> None: ...


class ProductTaskSubmissionBody(BaseModel):
    """Caller-controlled Task intent; Product identity and execution pins stay server-owned."""

    model_config = ConfigDict(extra="forbid")

    expected_project_revision: PositiveRevision
    goal: NonBlankText
    acceptance_criteria: tuple[NonBlankText, ...] = Field(min_length=1)
    constraints: tuple[NonBlankText, ...] = ()
    display_title: DisplayTitle | None = None
    client_request_id: OpaqueId

    @field_validator("goal", mode="after")
    @classmethod
    def validate_goal_text(cls, value: str) -> str:
        if _CONTROL.search(value):
            raise ValueError("goal contains control characters")
        return value

    @field_validator("acceptance_criteria", "constraints", mode="after")
    @classmethod
    def validate_text_items(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(_CONTROL.search(value) for value in values):
            raise ValueError("text contains control characters")
        return values


class ProductCodexCreditUseBody(BaseModel):
    """Requested credit-use switch value for one Codex profile."""

    model_config = ConfigDict(extra="forbid")

    allowed: StrictBool


class ProductCodexProfileCreateBody(BaseModel):
    """Caller-chosen ID and display name for a new disabled Codex profile; no other field."""

    model_config = ConfigDict(extra="forbid")

    profile_id: StrictStr
    display_name: StrictStr


class ProductAttemptReconcileBody(BaseModel):
    """Explicit user reason; scope is supplied only by the route."""

    model_config = ConfigDict(extra="forbid")

    run_id: OpaqueId
    reason: ReconciliationReason


class ProductTaskResumeBody(BaseModel):
    """Caller identity for one explicit resume request; Task scope comes from the route."""

    model_config = ConfigDict(extra="forbid")

    client_request_id: OpaqueId


class ProductDrupalRolloutBody(BaseModel):
    """Explicit review target and exact PR destination for one read-only check."""

    model_config = ConfigDict(extra="forbid")

    run_id: OpaqueId
    artifact_id: OpaqueId
    sha256: Sha256Digest
    target_commit: GitCommitId


class ProductRuntimeCommandBody(BaseModel):
    """One exact Runtime command and its explicit Product launch selection."""

    model_config = ConfigDict(extra="forbid")

    command: RuntimeCommand
    execution_basis: Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"]

    @model_validator(mode="after")
    def validate_selection(self) -> ProductRuntimeCommandBody:
        if self.command.operation == "START":
            if self.command.execution_basis != self.execution_basis:
                raise ValueError("START execution basis must match the explicit selection")
        elif self.command.execution_basis is not None:
            raise ValueError("STOP commands must not select an execution basis")
        return self


class ProductTaskResumeReceiptBody(BaseModel):
    """Public durable resume receipt; delivery state is not Task state."""

    model_config = ConfigDict(extra="forbid")

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    sequence: PositiveRevision
    delivery_state: Literal["QUEUED", "DELIVERED", "UNRESOLVED"]
    recorded_at: AwareUtcTimestamp


class ProductTaskResumeResponseBody(BaseModel):
    """Queue acceptance response for one Product Task resume request."""

    model_config = ConfigDict(extra="forbid")

    resume: ProductTaskResumeReceiptBody


class ProductTaskCancellationBody(BaseModel):
    """Caller identity for one cancellation intent; Task scope comes from the route."""

    model_config = ConfigDict(extra="forbid")

    client_request_id: OpaqueId


class ProductTaskCancellationReceiptBody(BaseModel):
    """Public receipt for durable cancellation intent acceptance."""

    model_config = ConfigDict(extra="forbid")

    project_id: OpaqueId
    task_id: OpaqueId
    client_request_id: OpaqueId
    sequence: PositiveRevision
    request_status: Literal["REQUESTED"]
    recorded_at: AwareUtcTimestamp


class ProductTaskCancellationResponseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cancellation: ProductTaskCancellationReceiptBody


class ProductTaskReviewBody(BaseModel):
    """The local operator decision bound to the exact result shown for review."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVED", "REJECTED"]
    result_artifact_id: OpaqueId
    result_artifact_sha256: Sha256Digest


class ProductTaskReviewReceiptBody(BaseModel):
    """Verified durable user-review decision and Task closure receipt."""

    model_config = ConfigDict(extra="forbid")

    project_id: OpaqueId
    task_id: OpaqueId
    decision: Literal["APPROVED", "REJECTED"]
    task_state: Literal["COMPLETED", "FAILED"]
    task_revision: PositiveRevision
    run_id: OpaqueId
    result_artifact_id: OpaqueId
    result_artifact_sha256: Sha256Digest
    head_commit_id: GitCommitId
    actor_id: OpaqueId
    decided_at: AwareUtcTimestamp


class ProductTaskReviewResponseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review: ProductTaskReviewReceiptBody


class ProductProjectSummaryBody(BaseModel):
    """Bounded identity metadata for one existing Product Project."""

    model_config = ConfigDict(extra="forbid")

    project_id: OpaqueId
    name: str
    config_revision: PositiveRevision


class ProductProjectContextBody(BaseModel):
    """Read-only current composition and selected submission snapshot metadata."""

    model_config = ConfigDict(extra="forbid")

    project_id: OpaqueId
    project_name: str
    project_revision: PositiveRevision
    snapshot_id: OpaqueId
    role: dict[str, Any]
    agent_candidates: tuple[dict[str, Any], ...]
    instruction_layers: tuple[dict[str, str], ...]
    notice: str


class ProductTaskSubmissionService:
    """Validate and durably queue one Product request without creating a Task or dispatching."""

    def __init__(
        self,
        resources: _ProductTaskApiResources,
        *,
        snapshot_selector: ProductTaskSnapshotSelector,
        runtime_head_reader: _ProductRuntimeHeadReader | None = None,
        expected_runtime_id: str | None = None,
        runtime_controller_factory: ProductRuntimeControllerFactory | None = None,
        codex_verifier_factory: VerifierFactory | None = None,
        codex_login_port: CodexLoginPort | None = None,
        attempt_reconciler: Callable[[str, str, str, str, str], Any] | None = None,
    ) -> None:
        if not callable(getattr(resources, "validate", None)):
            raise ValueError("existing Product Runtime resources are required")
        if not callable(getattr(snapshot_selector, "select_snapshot", None)):
            raise ValueError("a server-owned Product snapshot selector is required")
        if (runtime_head_reader is None) != (expected_runtime_id is None):
            raise ValueError("Product Runtime journal binding is incomplete")
        if runtime_head_reader is not None and not callable(
            getattr(runtime_head_reader, "get_head", None)
        ):
            raise ValueError("a read-only Product Runtime head reader is required")
        if expected_runtime_id is not None:
            try:
                _ID.validate_python(expected_runtime_id, strict=True)
            except (ValidationError, TypeError, ValueError) as error:
                raise ValueError("Product Runtime identity is invalid") from error
        self._attempt_reconciler = attempt_reconciler
        self._resources = resources
        self._snapshot_selector = snapshot_selector
        self._runtime_head_reader = runtime_head_reader
        self._expected_runtime_id = expected_runtime_id
        self._runtime_controller_factory = runtime_controller_factory
        self._codex_verifier_factory = codex_verifier_factory
        self._codex_login_port: CodexLoginPort = codex_login_port or TerminalCommandLoginPort()

    def codex_profiles(self) -> dict[str, Any]:
        """Return Codex profile state; reads records only, with no provider call or secret bytes."""
        from agent_harness.control_plane.codex_profile_status import read_codex_profiles

        try:
            self._resources.validate()
            return read_codex_profiles(
                self._resources, verifier_composed=self._codex_verifier_factory is not None
            )
        except Exception as error:
            raise ProductTaskApiError(
                503, "product_profiles_unavailable", "the Codex profile status is unavailable"
            ) from error

    def codex_profile_create(self, profile_id: str, display_name: str) -> dict[str, Any]:
        """Create one disabled Codex profile; refusals carry fixed codes only."""
        try:
            self._resources.validate()
            return self._codex_operations().create(profile_id, display_name)
        except CodexProfileOperationRefused as error:
            raise ProductTaskApiError(error.status, error.code, error.message) from None
        except Exception as error:
            raise ProductTaskApiError(
                503, "codex_profile_unavailable", "the Codex profile operation is unavailable"
            ) from error

    def codex_profile_action(
        self, profile_id: str, action: str, *, allowed: bool | None = None
    ) -> dict[str, Any]:
        """Run one supported Codex account operation; refusals carry fixed codes only."""
        try:
            self._resources.validate()
            operations = self._codex_operations()
            if action == "observe":
                return operations.observe(profile_id)
            if action == "verify":
                return operations.verify(profile_id)
            if action == "login":
                return operations.login(profile_id)
            if action == "disable":
                return operations.disable(profile_id)
            if action == "remove":
                return operations.remove(profile_id)
            if action == "enable":
                return operations.enable(profile_id)
            if action == "credit_use" and allowed is not None:
                return operations.set_credit_use(profile_id, allowed)
            raise ValueError("unsupported Codex profile action")
        except CodexProfileOperationRefused as error:
            raise ProductTaskApiError(error.status, error.code, error.message) from None
        except Exception as error:
            raise ProductTaskApiError(
                503, "codex_profile_unavailable", "the Codex profile operation is unavailable"
            ) from error

    def _codex_operations(self) -> CodexProfileOperations:
        return CodexProfileOperations(
            self._resources,
            runtime_head_reader=self._runtime_head_reader,
            verifier_factory=self._codex_verifier_factory,
            login_port=self._codex_login_port,
        )

    def runtime_status(self) -> dict[str, Any]:
        """Return validated journal facts without observing or claiming process liveness."""
        reader = self._runtime_head_reader
        expected_runtime_id = self._expected_runtime_id
        if reader is None or expected_runtime_id is None:
            raise _runtime_status_unavailable()
        try:
            self._resources.validate()
            try:
                head = reader.get_head()
            finally:
                self._resources.validate()
            if not isinstance(head, RuntimeControlHead):
                raise ValueError("Runtime control head is invalid or mismatched")
            head = RuntimeControlHead.model_validate(head.model_dump(warnings=False), strict=True)
            if head.runtime_id != expected_runtime_id:
                raise ValueError("Runtime control head is invalid or mismatched")
            owner = head.owner
            if owner is not None and (
                owner.identity.runtime_id != expected_runtime_id
                or owner.identity.generation != head.last_generation
            ):
                raise ValueError("Runtime control owner does not match the bound Runtime")
            observed_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            return {
                "runtime_id": head.runtime_id,
                "observed_at": observed_at,
                "journal_revision": head.revision,
                "last_generation": head.last_generation,
                "recovery_only": head.recovery_only,
                "recorded_owner": (
                    None
                    if owner is None
                    else {
                        "state": owner.state,
                        "generation": owner.identity.generation,
                        "execution_basis": owner.execution_basis,
                        "created_at": owner.created_at.isoformat().replace("+00:00", "Z"),
                        "updated_at": owner.updated_at.isoformat().replace("+00:00", "Z"),
                        "finished_at": (
                            None
                            if owner.finished_at is None
                            else owner.finished_at.isoformat().replace("+00:00", "Z")
                        ),
                    }
                ),
                "start_command": _runtime_command_summary(head.start_command),
                "stop_command": _runtime_command_summary(head.stop_command),
            }
        except Exception as error:
            raise _runtime_status_unavailable() from error

    def runtime_command(self, body: ProductRuntimeCommandBody) -> dict[str, Any]:
        """Execute one exact Product START/STOP through the existing process controller."""
        reader = self._runtime_head_reader
        expected_runtime_id = self._expected_runtime_id
        factory = self._runtime_controller_factory
        if reader is None or expected_runtime_id is None or factory is None:
            raise ProductTaskApiError(
                503,
                "product_runtime_commands_unavailable",
                "Product Runtime commands are not configured",
            )
        command = body.command
        if command.runtime_id != expected_runtime_id:
            raise ProductTaskApiError(
                422, "invalid_request", "the Runtime command identity is invalid"
            )
        try:
            self._resources.validate()
            controller = factory(body.execution_basis)
            if command.operation == "START":
                result = controller.start(command)
            else:
                result = controller.stop(command)
            self._resources.validate()
            record = result.command
            if record is not None and record.command != command:
                raise ValueError("Runtime controller returned a different command")
            inspection = result.inspection
            return {
                "command": None if record is None else _runtime_command_summary(record),
                "execution_basis": body.execution_basis,
                "inspection_status": inspection.status,
                "lock_status": inspection.lock_status,
                "spawned_candidate": result.spawned_candidate,
                "wait_status": result.wait_status,
            }
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise ProductTaskApiError(
                503,
                "product_runtime_command_unresolved",
                "the Runtime command result is unavailable or unresolved",
            ) from error

    def list_projects(self) -> tuple[ProductProjectSummaryBody, ...]:
        """Read current metadata for the unique Projects bound to existing resources."""
        try:
            self._resources.validate()
            bindings = self._resources.bindings
            if not isinstance(bindings, (tuple, list)) or not 1 <= len(bindings) <= 16:
                raise ValueError("Product Project bindings are invalid")

            project_ids: set[str] = set()
            result: list[ProductProjectSummaryBody] = []
            for binding in bindings:
                project_id = _ID.validate_python(binding.project_id, strict=True)
                role_id = _ID.validate_python(binding.role_id, strict=True)
                if project_id in project_ids:
                    raise ValueError("Product Project bindings are duplicated")
                project_ids.add(project_id)

                current = self._resources.configuration.get_latest_project(project_id)
                if current is None or current.project_id != project_id:
                    raise ValueError("bound Product Project is unavailable")
                if role_id not in current.enabled_role_ids:
                    raise ValueError("bound Product Role is not enabled")
                exact = self._resources.configuration.get_project_revision(
                    project_id, current.config_revision
                )
                if exact is None or exact != current or exact.project_id != project_id:
                    raise ValueError("bound Product Project revision is inconsistent")
                result.append(
                    ProductProjectSummaryBody(
                        project_id=project_id,
                        name=current.name,
                        config_revision=current.config_revision,
                    )
                )

            self._resources.validate()
            return tuple(sorted(result, key=lambda item: item.project_id))
        except Exception as error:
            raise _projects_unavailable() from error

    def project_context(self, project_id: str, expected_revision: int) -> ProductProjectContextBody:
        """Read the exact current composition selected for submission; never exposes profiles."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            revision = _REVISION.validate_python(expected_revision, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Project context selectors are invalid"
            ) from error
        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
            if project is None or binding is None:
                raise ProductTaskApiError(404, "not_found", "the Product Project was not found")
            if project.config_revision != revision:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is stale"
                )
            exact_project = self._resources.configuration.get_project_revision(
                valid_project_id, revision
            )
            if exact_project is None or exact_project != project:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is unavailable"
                )
            snapshot_id = self._snapshot_selector.select_snapshot(valid_project_id, revision)
            if snapshot_id is None:
                raise ProductTaskApiError(
                    409,
                    "product_snapshot_unavailable",
                    "no accepted Product snapshot is available for this Project revision",
                )
            valid_snapshot_id = _ID.validate_python(snapshot_id, strict=True)
            snapshot = self._resources.configuration.get_snapshot(
                valid_project_id, valid_snapshot_id
            )
            snapshot = self._validate_snapshot(snapshot, exact_project, binding.role_id)
            role = next(item for item in snapshot.roles if item.role_id == binding.role_id)
            role_override = next(
                (
                    item
                    for item in exact_project.role_instruction_overrides
                    if item.role_id == role.role_id
                ),
                None,
            )
            agents = tuple(
                item
                for item in snapshot.agents
                if item.role_id == binding.role_id
                and item.agent_id in exact_project.enabled_agent_ids
            )
            if not agents:
                raise ValueError("the accepted Product snapshot has no eligible Agents")
            agent_context = []
            for agent in agents:
                override = next(
                    (
                        item
                        for item in exact_project.agent_instruction_overrides
                        if item.agent_id == agent.agent_id
                    ),
                    None,
                )
                agent_context.append(
                    {
                        "agent_id": agent.agent_id,
                        "name": agent.name,
                        "revision": agent.revision,
                        "instruction_layers": (
                            {"name": "Agent base instructions", "text": agent.instructions or ""},
                            {
                                "name": "Project Agent override",
                                "text": "" if override is None else override.instructions,
                            },
                        ),
                    }
                )
            layers = (
                {"name": "Global instructions", "text": snapshot.global_instructions.text},
                {"name": "Project instructions", "text": exact_project.instructions},
                {"name": "Role base instructions", "text": role.base_instructions},
                {
                    "name": "Project Role override",
                    "text": "" if role_override is None else role_override.instructions,
                },
            )
            self._resources.validate()
            return ProductProjectContextBody(
                project_id=valid_project_id,
                project_name=exact_project.name,
                project_revision=revision,
                snapshot_id=valid_snapshot_id,
                role={"role_id": role.role_id, "name": role.name, "revision": role.revision},
                agent_candidates=tuple(agent_context),
                instruction_layers=layers,
                notice=(
                    "This is snapshot context for the current Project revision. The runner appends "
                    "the request goal, constraints and criteria. Snapshot Agents are candidates; "
                    "live eligibility and Agent selection are not checked. Existing Tasks keep "
                    "their recorded snapshot and are not repinned when context changes."
                ),
            )
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise ProductTaskApiError(
                503, "product_context_unavailable", "the Product Project context is unavailable"
            ) from error

    def submit(self, project_id: str, body: ProductTaskSubmissionBody) -> StoredProductSubmission:
        """Queue a validated request, resolving exact retries before current Project checks."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            request = ProductTaskSubmissionRequest(
                project_id=valid_project_id,
                client_request_id=body.client_request_id,
                expected_project_revision=body.expected_project_revision,
                goal=body.goal,
                acceptance_criteria=body.acceptance_criteria,
                constraints=body.constraints,
                display_title=body.display_title,
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product request is invalid"
            ) from error

        try:
            self._resources.validate()
            existing = self._resources.submissions.get_by_request(
                request.project_id, request.client_request_id
            )
        except Exception as error:
            raise _unavailable() from error

        if existing is not None:
            if existing.request.canonical_request_json != request.canonical_request_json:
                raise ProductTaskApiError(
                    409,
                    "submission_conflict",
                    "the Project request ID already contains different request data",
                )
            return existing

        try:
            project = self._resources.configuration.get_latest_project(request.project_id)
            if project is None:
                raise ProductTaskApiError(404, "not_found", "the Product Project was not found")
            if project.config_revision != request.expected_project_revision:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is stale"
                )
            exact_project = self._resources.configuration.get_project_revision(
                request.project_id, request.expected_project_revision
            )
            if exact_project is None or exact_project != project:
                raise ProductTaskApiError(
                    409, "revision_conflict", "the expected Project revision is unavailable"
                )

            binding = next(
                (
                    item
                    for item in self._resources.bindings
                    if item.project_id == request.project_id
                ),
                None,
            )
            if binding is None or binding.role_id not in project.enabled_role_ids:
                raise ProductTaskApiError(404, "not_found", "the Product Project was not found")

            snapshot_id = self._snapshot_selector.select_snapshot(
                request.project_id, request.expected_project_revision
            )
            if snapshot_id is None:
                raise ProductTaskApiError(
                    409,
                    "product_snapshot_unavailable",
                    "no accepted Product snapshot is available for this Project revision",
                )
            valid_snapshot_id = _ID.validate_python(snapshot_id, strict=True)
            snapshot = self._resources.configuration.get_snapshot(
                request.project_id, valid_snapshot_id
            )
            snapshot = self._validate_snapshot(snapshot, exact_project, binding.role_id)
        except ProductTaskApiError:
            raise
        except (StorageError, OSError) as error:
            raise _unavailable() from error
        except Exception as error:
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product configuration is unavailable",
            ) from error

        try:
            stored = self._resources.submissions.register(
                request.canonical_request_json.encode("ascii"), snapshot.snapshot_id
            )
            return stored
        except ProductSubmissionConflict as error:
            raise ProductTaskApiError(
                409,
                "submission_conflict",
                "the Project request ID already contains different request data",
            ) from error
        except (ProductSubmissionInvalidInput, ProductSubmissionStoreFull, StorageError) as error:
            raise _unavailable() from error
        except Exception as error:
            raise _unavailable() from error

    def list_tasks(
        self,
        project_id: str,
        *,
        cursor: str | None,
        page_size: int,
    ) -> TaskPage:
        """Read one bounded Project page from the authoritative current Task journal."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Project identifier is invalid"
            ) from error
        if type(page_size) is not int or not 1 <= page_size <= _MAX_TASK_PAGE_SIZE:
            raise ProductTaskApiError(
                400, "invalid_page_size", "the Task page size must be from 1 through 128"
            )
        after = _decode_task_page_cursor(cursor, valid_project_id)

        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except Exception as error:
            raise _unavailable() from error

        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Project was not found")

        try:
            store = self._resources.tasks
            list_task_page = getattr(store, "list_project_task_head_records", None)
            if not callable(list_task_page):
                list_task_page = store.list_project_tasks
            page = list_task_page(valid_project_id, after=after, page_size=page_size)
            if (
                not isinstance(page, TaskPage)
                or len(page.items) > page_size
                or any(
                    item.task.project_id != valid_project_id
                    or item.task.runner_kind != "PRODUCT"
                    or (
                        item.current_run is not None
                        and (
                            item.current_run.project_id != valid_project_id
                            or item.current_run.task_id != item.task.task_id
                        )
                    )
                    for item in page.items
                )
                or (
                    page.next_cursor is not None and page.next_cursor.project_id != valid_project_id
                )
            ):
                raise ValueError("TaskStore returned an invalid Project page")
            return page
        except Exception as error:
            raise _unavailable() from error

    def get_task(
        self, project_id: str, task_id: str, *, include_run_progress: bool = True
    ) -> dict[str, Any]:
        """Return one exact Product Task journal head and scoped history metadata."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Project or Task identifier is invalid"
            ) from error

        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except Exception as error:
            raise _unavailable() from error
        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Task was not found")

        key = TaskKey(project_id=valid_project_id, task_id=valid_task_id)
        try:
            stored = self._resources.tasks.get_task(key)
            if (
                stored is None
                or stored.task.project_id != valid_project_id
                or stored.task.task_id != valid_task_id
            ):
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            if stored.task.runner_kind != "PRODUCT":
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            if stored.storage_revision <= 0:
                raise ValueError("TaskStore returned an invalid journal revision")

            current_run: dict[str, Any] | None = None
            current_run_progress: dict[str, Any] | None = None
            run_storage_revision: int | None = None
            if stored.current_run is not None:
                scope = stored.current_run
                if scope.project_id != valid_project_id or scope.task_id != valid_task_id:
                    raise ValueError("TaskStore returned a mismatched current Run scope")
                bundle = self._resources.execution.get_run_bundle(scope)
                if (
                    not isinstance(bundle, StoredExecutionBundle)
                    or bundle.scope != scope
                    or bundle.bundle.run.scope != scope
                    or bundle.bundle.task.project_id != valid_project_id
                    or bundle.bundle.task.task_id != valid_task_id
                    or bundle.bundle.task.runner_kind != "PRODUCT"
                    or bundle.bundle.snapshot.snapshot_id != stored.task.snapshot_id
                    or bundle.bundle.run.snapshot_id != stored.task.snapshot_id
                    or immutable_task_inputs(bundle.bundle.task)
                    != immutable_task_inputs(stored.task)
                ):
                    raise ValueError("current Run history is missing or mismatched")
                run_storage_revision = bundle.storage_revision
                run = bundle.bundle.run
                current_run = {
                    "run_id": run.scope.run_id,
                    "state": run.state,
                    "storage_revision": bundle.storage_revision,
                    "created_at": _timestamp(run.created_at),
                    "updated_at": _timestamp(run.updated_at),
                    "finished_at": None if run.finished_at is None else _timestamp(run.finished_at),
                }
                if include_run_progress:
                    current_run_progress = _run_progress(bundle)

            if (
                len(stored.task.result_artifact_refs) + len(stored.task.validation_artifact_refs)
                > _MAX_TASK_ARTIFACTS
            ):
                raise ValueError("Task artifact summary exceeds its bound")
            references = (
                *(("RESULT", reference) for reference in stored.task.result_artifact_refs),
                *(("VALIDATION", reference) for reference in stored.task.validation_artifact_refs),
            )
            artifacts: list[dict[str, Any]] = []
            artifact_records: dict[tuple[str, str, str, str], ArtifactRecord] = {}
            artifact_runs: dict[str, set[str]] = {}
            for category, reference in references:
                if (
                    reference.scope.project_id != valid_project_id
                    or reference.scope.task_id != valid_task_id
                ):
                    raise ValueError("Task artifact reference is outside its scope")
                artifact = self._resources.execution.get_artifact(reference)
                if (
                    not isinstance(artifact, ArtifactRecord)
                    or artifact.artifact_id != reference.artifact_id
                    or artifact.scope != reference.scope
                ):
                    raise ValueError("declared artifact history is missing or mismatched")
                artifacts.append(_artifact_summary(artifact, category))
                artifact_key = (
                    reference.artifact_id,
                    reference.scope.project_id,
                    reference.scope.task_id,
                    reference.scope.run_id,
                )
                artifact_records[artifact_key] = artifact
                artifact_runs.setdefault(reference.artifact_id, set()).add(reference.scope.run_id)

            review_target: dict[str, Any] | None = None
            result_references = stored.task.result_artifact_refs
            if (
                stored.task.state == "WAITING_FOR_APPROVAL"
                and stored.review is None
                and stored.current_run is not None
                and result_references
            ):
                candidate = result_references[-1]
                candidate_key = (
                    candidate.artifact_id,
                    candidate.scope.project_id,
                    candidate.scope.task_id,
                    candidate.scope.run_id,
                )
                candidate_record = artifact_records.get(candidate_key)
                if (
                    candidate.scope == stored.current_run
                    and artifact_runs.get(candidate.artifact_id) == {stored.current_run.run_id}
                    and candidate_record is not None
                ):
                    review_target = {
                        "run_id": candidate.scope.run_id,
                        "artifact_id": candidate_record.artifact_id,
                        "sha256": candidate_record.content_sha256,
                        "byte_count": candidate_record.byte_count,
                        "media_type": candidate_record.media_type,
                    }

            task = stored.task
            task_detail: dict[str, Any] = {
                "project_id": task.project_id,
                "task_id": task.task_id,
                "snapshot_id": task.snapshot_id,
                "goal": task.goal,
                "constraints": task.constraints,
                "acceptance_criteria": task.acceptance_criteria,
                "state": task.state,
                "revision": stored.storage_revision,
                "created_at": _timestamp(task.created_at),
                "updated_at": _timestamp(task.updated_at),
                "finished_at": None if task.finished_at is None else _timestamp(task.finished_at),
            }
            if task.display_title is not None:
                task_detail["display_title"] = task.display_title
            detail = {
                "task": task_detail,
                "current_run": current_run,
                "artifacts": artifacts,
                "review_target": review_target,
                "evidence": {
                    "task_journal_revision": stored.storage_revision,
                    "current_run_storage_revision": run_storage_revision,
                },
            }
            if current_run_progress is not None:
                detail["current_run_progress"] = current_run_progress
            return detail
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise _detail_unavailable() from error

    def reconcile_attempt(
        self, project_id: str, task_id: str, attempt_id: str, body: ProductAttemptReconcileBody
    ) -> dict[str, str]:
        """Reconcile only an UNKNOWN Attempt displayed in this current Task Run."""
        try:
            valid_attempt_id = _ID.validate_python(attempt_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Attempt identifier is invalid"
            ) from error
        if self._attempt_reconciler is None:
            raise ProductTaskApiError(
                503, "reconciliation_unavailable", "Attempt reconciliation is unavailable"
            )
        detail = self.get_task(project_id, task_id)
        progress = detail.get("current_run_progress") or {}
        attempts = [
            attempt
            for step in progress.get("steps", [])
            for attempt in step["attempts"]
            if attempt["attempt_id"] == valid_attempt_id and attempt["outcome"] == "UNKNOWN"
        ]
        if (
            detail["task"]["state"] != "RECOVERING"
            or detail["current_run"] is None
            or detail["current_run"]["run_id"] != body.run_id
            or len(attempts) != 1
        ):
            raise ProductTaskApiError(
                409,
                "reconciliation_ineligible",
                "the current Task does not show this UNKNOWN Attempt",
            )
        try:
            result = self._attempt_reconciler(
                project_id, task_id, body.run_id, valid_attempt_id, body.reason
            )
            if (
                result.scope.project_id != project_id
                or result.scope.task_id != task_id
                or result.scope.run_id != detail["current_run"]["run_id"]
                or result.attempt_id != valid_attempt_id
                or result.status != "RECONCILED"
                or result.attempt_outcome != "FAILED"
            ):
                raise ValueError("unexpected reconciliation result")
        except Exception as error:
            raise ProductTaskApiError(
                409,
                "reconciliation_refused",
                "Attempt reconciliation was refused or its outcome is unresolved. "
                "Refresh Task details before another decision.",
            ) from error
        return {"attempt_id": valid_attempt_id, "outcome": "FAILED", "effects": "UNKNOWN"}

    def resume_task(
        self, project_id: str, task_id: str, body: ProductTaskResumeBody
    ) -> StoredProductTaskResumeRequest:
        """Persist a scoped resume request without recovering or dispatching the Task."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
            request = ProductTaskResumeRequest(
                project_id=valid_project_id,
                task_id=valid_task_id,
                client_request_id=body.client_request_id,
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Task resume request is invalid"
            ) from error

        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except Exception as error:
            raise _resume_unavailable() from error
        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Task was not found")

        try:
            stored_task = self._resources.tasks.get_task(
                TaskKey(project_id=valid_project_id, task_id=valid_task_id)
            )
            if (
                stored_task is None
                or stored_task.task.project_id != valid_project_id
                or stored_task.task.task_id != valid_task_id
                or stored_task.task.runner_kind != "PRODUCT"
            ):
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            if stored_task.storage_revision <= 0:
                raise ValueError("TaskStore returned an invalid journal revision")
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise _resume_unavailable() from error

        try:
            stored = self._resources.task_resumes.register(
                request.canonical_request_json.encode("ascii")
            )
            if (
                not isinstance(stored, StoredProductTaskResumeRequest)
                or stored.request.canonical_request_json != request.canonical_request_json
            ):
                raise ValueError("resume store returned a mismatched request receipt")
            return stored
        except ProductTaskResumeConflict as error:
            raise ProductTaskApiError(
                409,
                "resume_conflict",
                "the Product Task resume identity conflicts with retained data",
            ) from error
        except ProductTaskResumeInvalidInput as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Task resume request is invalid"
            ) from error
        except (ProductTaskResumeStoreFull, StorageError, OSError) as error:
            raise _resume_unavailable() from error
        except Exception as error:
            raise _resume_unavailable() from error

    def cancel_task(
        self, project_id: str, task_id: str, body: ProductTaskCancellationBody
    ) -> StoredProductTaskCancellation:
        """Persist scoped cancellation intent without changing Task state or dispatching."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
            request = ProductTaskCancellationRequest(
                project_id=valid_project_id,
                task_id=valid_task_id,
                client_request_id=body.client_request_id,
            )
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Task cancellation request is invalid"
            ) from error

        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except Exception as error:
            raise _cancellation_unavailable() from error
        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Task was not found")

        try:
            stored_task = self._resources.tasks.get_task(
                TaskKey(project_id=valid_project_id, task_id=valid_task_id)
            )
            if (
                stored_task is None
                or stored_task.task.project_id != valid_project_id
                or stored_task.task.task_id != valid_task_id
                or stored_task.task.runner_kind != "PRODUCT"
            ):
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            if stored_task.storage_revision <= 0:
                raise ValueError("TaskStore returned an invalid journal revision")
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise _cancellation_unavailable() from error

        try:
            stored = self._resources.task_cancellations.register(
                request.canonical_request_json.encode("ascii")
            )
            if (
                not isinstance(stored, StoredProductTaskCancellation)
                or stored.request.canonical_request_json != request.canonical_request_json
            ):
                raise ValueError("cancellation store returned a mismatched request receipt")
            return stored
        except ProductTaskCancellationConflict as error:
            raise ProductTaskApiError(
                409,
                "cancellation_conflict",
                "the Product Task cancellation identity conflicts with retained data",
            ) from error
        except ProductTaskCancellationInvalidInput as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Task cancellation request is invalid"
            ) from error
        except (ProductTaskCancellationStoreFull, StorageError, OSError) as error:
            raise _cancellation_unavailable() from error
        except Exception as error:
            raise _cancellation_unavailable() from error

    async def review_task(
        self, project_id: str, task_id: str, body: ProductTaskReviewBody
    ) -> ProductTaskReviewResponseBody:
        """Record the local user's exact-result decision and verify durable closure."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product Task review request is invalid"
            ) from error

        try:
            await run_in_threadpool(self._resources.validate)
            project = await run_in_threadpool(
                self._resources.configuration.get_latest_project, valid_project_id
            )
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except StorageUnavailable as error:
            raise _review_busy() from error
        except Exception as error:
            raise _review_unavailable() from error
        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Task was not found")

        key = TaskKey(project_id=valid_project_id, task_id=valid_task_id)
        try:
            stored = await run_in_threadpool(self._resources.tasks.get_task, key)
            if (
                stored is None
                or stored.task.project_id != valid_project_id
                or stored.task.task_id != valid_task_id
                or stored.task.runner_kind != "PRODUCT"
            ):
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            if stored.storage_revision <= 0:
                raise ValueError("TaskStore returned an invalid journal revision")
            runner = cast(_ProductTaskReviewRunner, binding.runner)
            if not callable(getattr(runner, "record_review", None)):
                raise ValueError("Product binding has no review runner")
        except ProductTaskApiError:
            raise
        except StorageUnavailable as error:
            raise _review_busy() from error
        except Exception as error:
            raise _review_unavailable() from error

        try:
            outcome = await runner.record_review(
                key,
                decision=body.decision,
                actor_id=_LOCAL_OPERATOR_ID,
                expected_result_artifact_id=body.result_artifact_id,
                expected_result_artifact_sha256=body.result_artifact_sha256,
            )
        except (RunnerBusy, StorageUnavailable) as error:
            raise _review_busy() from error
        except (RunnerBlocked, RunnerConflict, RunnerRefused, TaskClosureConflict) as error:
            raise ProductTaskApiError(
                409,
                "review_conflict",
                "the Product Task or reviewed result changed; reload the current result",
            ) from error
        except TaskClosureIneligible as error:
            raise ProductTaskApiError(
                409,
                "review_conflict",
                "the Product Task is not eligible for this review decision",
            ) from error
        except Exception as error:
            raise _review_unavailable() from error

        try:
            try:
                closed = await run_in_threadpool(self._resources.tasks.get_task, key)
            except StorageUnavailable as error:
                raise _review_busy() from error
            if (
                not isinstance(closed, StoredTaskRecord)
                or closed.task.project_id != valid_project_id
                or closed.task.task_id != valid_task_id
                or closed.task.runner_kind != "PRODUCT"
                or closed.storage_revision <= 0
                or closed.current_run is None
                or closed.closure is None
                or closed.closure.run_state != "COMPLETED"
                or outcome.status != "CLOSED"
                or outcome.task_state != closed.task.state
                or closed.task.state not in {"COMPLETED", "FAILED"}
                or closed.task.finished_at is None
                or closed.review is None
            ):
                raise ValueError("ProductRunner did not return a verified closed Task")
            review: TaskReviewDecision = closed.review
            result_references = closed.task.result_artifact_refs
            if (
                review.decision != body.decision
                or review.actor_id != _LOCAL_OPERATOR_ID
                or review.result_artifact.artifact_id != body.result_artifact_id
                or review.result_artifact_sha256 != body.result_artifact_sha256
                or not result_references
                or review.result_artifact != result_references[-1]
                or review.result_artifact.scope != closed.current_run
            ):
                raise ValueError("stored review does not match the exact accepted request")
            bundle = await run_in_threadpool(
                self._resources.execution.get_run_bundle, closed.current_run
            )
            if (
                not isinstance(bundle, StoredExecutionBundle)
                or bundle.scope != closed.current_run
                or bundle.bundle.run.scope != closed.current_run
                or bundle.bundle.run.state != "COMPLETED"
                or bundle.storage_revision != closed.closure.run_storage_revision
                or bundle.bundle.task.runner_kind != "PRODUCT"
                or bundle.bundle.task.snapshot_id != closed.task.snapshot_id
                or immutable_task_inputs(bundle.bundle.task) != immutable_task_inputs(closed.task)
            ):
                raise ValueError("closed Run history is missing or mismatched")
            result_record = next(
                (
                    item
                    for item in bundle.bundle.artifacts
                    if item.artifact_id == review.result_artifact.artifact_id
                    and item.scope == review.result_artifact.scope
                ),
                None,
            )
            if (
                result_record is None
                or result_record.content_sha256 != review.result_artifact_sha256
            ):
                raise ValueError("closed Run does not contain the exact reviewed result")
            return ProductTaskReviewResponseBody(
                review=ProductTaskReviewReceiptBody(
                    project_id=valid_project_id,
                    task_id=valid_task_id,
                    decision=review.decision,
                    task_state=cast(Literal["COMPLETED", "FAILED"], closed.task.state),
                    task_revision=closed.storage_revision,
                    run_id=closed.current_run.run_id,
                    result_artifact_id=review.result_artifact.artifact_id,
                    result_artifact_sha256=review.result_artifact_sha256,
                    head_commit_id=review.head_commit_id,
                    actor_id=review.actor_id,
                    decided_at=review.decided_at,
                )
            )
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise _review_unavailable() from error

    def get_artifact(
        self, project_id: str, task_id: str, artifact_id: str
    ) -> tuple[bytes, ArtifactRecord, str]:
        """Return verified bytes for one unambiguous artifact declared by the exact Task."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
            valid_artifact_id = _ID.validate_python(artifact_id, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product artifact identifiers are invalid"
            ) from error

        try:
            self._resources.validate()
            project = self._resources.configuration.get_latest_project(valid_project_id)
            binding = next(
                (item for item in self._resources.bindings if item.project_id == valid_project_id),
                None,
            )
        except Exception as error:
            raise _artifact_unavailable() from error
        if (
            project is None
            or project.project_id != valid_project_id
            or binding is None
            or binding.role_id not in project.enabled_role_ids
        ):
            raise ProductTaskApiError(404, "not_found", "the Product Task was not found")

        try:
            stored = self._resources.tasks.get_task(
                TaskKey(project_id=valid_project_id, task_id=valid_task_id)
            )
            if (
                stored is None
                or stored.task.project_id != valid_project_id
                or stored.task.task_id != valid_task_id
                or stored.task.runner_kind != "PRODUCT"
            ):
                raise ProductTaskApiError(404, "not_found", "the Product Task was not found")
            references = (
                *stored.task.result_artifact_refs,
                *stored.task.validation_artifact_refs,
            )
            if len(references) > _MAX_TASK_ARTIFACTS:
                raise ValueError("Task artifact reference count exceeds its bound")
            selected: dict[tuple[str, str, str, str], ArtifactReference] = {}
            for reference in references:
                if reference.artifact_id != valid_artifact_id:
                    continue
                scope = reference.scope
                if scope.project_id != valid_project_id or scope.task_id != valid_task_id:
                    raise ValueError("declared artifact reference is outside its Task scope")
                key = (reference.artifact_id, scope.project_id, scope.task_id, scope.run_id)
                selected[key] = reference
            if not selected:
                raise ProductTaskApiError(404, "not_found", "the Product artifact was not found")
            if len(selected) > 1:
                raise ProductTaskApiError(
                    409,
                    "artifact_ambiguous",
                    "the Product artifact ID resolves to multiple Run scopes",
                )
            reference = next(iter(selected.values()))

            record = self._resources.execution.get_artifact(reference)
            if (
                not isinstance(record, ArtifactRecord)
                or record.artifact_id != reference.artifact_id
                or record.scope != reference.scope
            ):
                raise ValueError("declared artifact history is missing or mismatched")
            media_type = _safe_media_type(record.media_type)
            content = read_verified_artifact(
                reference,
                self._resources.execution,
                cast(ArtifactContentStore, self._resources.artifacts),
            )
            if self._resources.execution.get_artifact(reference) != record:
                raise ValueError("artifact history changed during verified content read")
            return content, record, media_type
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise _artifact_unavailable() from error

    def get_review_report(
        self,
        project_id: str,
        task_id: str,
        run_id: str,
        artifact_id: str,
        sha256: str,
    ) -> dict[str, Any]:
        """Return a canonical report only for the caller's unchanged exact review target."""
        try:
            valid_project_id = _ID.validate_python(project_id, strict=True)
            valid_task_id = _ID.validate_python(task_id, strict=True)
            valid_run_id = _ID.validate_python(run_id, strict=True)
            valid_artifact_id = _ID.validate_python(artifact_id, strict=True)
            valid_sha256 = TypeAdapter(Sha256Digest).validate_python(sha256, strict=True)
        except (ValidationError, TypeError, ValueError) as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product review report selectors are invalid"
            ) from error

        try:
            captured = self.get_task(valid_project_id, valid_task_id, include_run_progress=False)
            target = captured["review_target"]
            if not isinstance(target, dict) or (
                target.get("run_id") != valid_run_id
                or target.get("artifact_id") != valid_artifact_id
                or target.get("sha256") != valid_sha256
            ):
                raise _review_report_stale()
            captured_revision = captured["task"]["revision"]
            if (
                type(target.get("byte_count")) is not int
                or not 0 <= target["byte_count"] <= _MAX_CHANGE_REPORT_BYTES
                or target.get("media_type") != "application/json"
            ):
                raise _review_report_unavailable()

            reference = ArtifactReference(
                artifact_id=valid_artifact_id,
                scope=RunScope(
                    project_id=valid_project_id,
                    task_id=valid_task_id,
                    run_id=valid_run_id,
                ),
            )
            record = self._resources.execution.get_artifact(reference)
            if not _review_record_matches(record, target, reference):
                raise _review_report_unavailable()
            content = read_verified_artifact(
                reference,
                self._resources.execution,
                cast(ArtifactContentStore, self._resources.artifacts),
            )
            if (
                len(content) != target["byte_count"]
                or hashlib.sha256(content).hexdigest() != valid_sha256
                or len(content) > _MAX_CHANGE_REPORT_BYTES
            ):
                raise _review_report_unavailable()
            report: ProductChangeReport = decode_change_report(content)
            if report.project_id != valid_project_id or report.task_id != valid_task_id:
                raise _review_report_unavailable()
            if self._resources.execution.get_artifact(reference) != record:
                raise _review_report_unavailable()

            current = self.get_task(valid_project_id, valid_task_id, include_run_progress=False)
            if (
                current["task"]["revision"] != captured_revision
                or current["review_target"] != target
            ):
                raise _review_report_stale()
            self._resources.validate()
            return {"target": target, "report": report.model_dump(mode="json")}
        except ProductTaskApiError as error:
            if error.status in {404, 422} or error.code == "product_review_target_changed":
                raise
            raise _review_report_unavailable() from error
        except Exception as error:
            raise _review_report_unavailable() from error

    def inspect_drupal_rollout(
        self, project_id: str, task_id: str, body: ProductDrupalRolloutBody
    ) -> dict[str, Any]:
        """Inspect a published candidate against an explicitly supplied target commit."""
        try:
            before = self.get_task(project_id, task_id, include_run_progress=False)
            published = self.get_review_report(
                project_id, task_id, body.run_id, body.artifact_id, body.sha256
            )
            binding = next(
                (item for item in self._resources.bindings if item.project_id == project_id), None
            )
            if binding is None:
                raise ValueError("the Product Project binding is unavailable")
            candidate = published["report"]["head_commit_id"]
            result = binding.runner.inspect_drupal_rest_removals(
                TaskKey(project_id=project_id, task_id=task_id), body.target_commit, candidate
            )
            if (
                not isinstance(result, DrupalRolloutReview)
                or result.task_id != task_id
                or result.target_commit != body.target_commit
                or result.candidate_commit != candidate
            ):
                raise ValueError("the Drupal check returned mismatched evidence")
            after = self.get_task(project_id, task_id, include_run_progress=False)
            verified = self.get_review_report(
                project_id, task_id, body.run_id, body.artifact_id, body.sha256
            )
            if before["task"]["revision"] != after["task"]["revision"] or published != verified:
                raise _review_report_stale()
            return {
                "review_target": published["target"],
                "result": asdict(result),
                "requires_deployment_review": result.requires_deployment_review,
                "active_site_checked": False,
                "php_checks_run": False,
                "sonar_checked": False,
            }
        except ProductTaskApiError:
            raise
        except Exception as error:
            raise ProductTaskApiError(
                503, "drupal_rollout_unavailable", "the Drupal rollout check is unavailable"
            ) from error

    def _validate_snapshot(
        self,
        snapshot: ConfigurationSnapshot | None,
        project: ProjectDefinition,
        role_id: str,
    ) -> ConfigurationSnapshot:
        if (
            not isinstance(snapshot, ConfigurationSnapshot)
            or snapshot.project != project
            or snapshot.project.workspace_ref != PRODUCT_WORKSPACE_REF
            or role_id not in snapshot.project.enabled_role_ids
            or not any(role.role_id == role_id for role in snapshot.roles)
            or not any(agent.role_id == role_id for agent in snapshot.agents)
        ):
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product snapshot does not match this Project revision",
            )
        try:
            require_product_snapshot(cast(ProductCatalog, self._resources.catalog), snapshot)
        except ProductSnapshotError as error:
            raise ProductTaskApiError(
                409,
                "product_configuration_unavailable",
                "the accepted Product snapshot is not currently approved",
            ) from error
        return snapshot


class ProductTaskApiCompositionError(Exception):
    """Existing Product resources could not be composed for the queue-only API."""


def open_existing_product_task_submission_service(
    state_root: Path,
    runtime_id: str,
    *,
    snapshot_selector: PinnedProductTaskSnapshotSelector,
) -> ProductTaskSubmissionService:
    """Open pinned Product resources without Runtime startup or invocation-store migration."""
    from agent_harness.runtime.product_control import ProductRuntimeCommandService
    from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory

    if not isinstance(state_root, Path):
        raise ProductTaskApiCompositionError("Product API state root is invalid")
    if not isinstance(snapshot_selector, PinnedProductTaskSnapshotSelector):
        raise ProductTaskApiCompositionError("Product API snapshot bindings are invalid")
    try:
        commands = ProductRuntimeCommandService(state_root, runtime_id)
        before = commands.pin_launch_binding()
        resources = ProductRuntimeResourceFactory(
            state_root,
            runtime_id,
            expected_provider_runtime_digest=before.provider_runtime_digest,
            allow_queue_only_agent_bindings=True,
            allow_invocation_migrations=False,
        ).open_existing()
        resources.validate()
        after = commands.pin_launch_binding()
        if before != after:
            raise ValueError("Product Runtime resources changed during API composition")
        project_ids = {binding.project_id for binding in resources.bindings}
        if not snapshot_selector.project_ids.issubset(project_ids):
            raise ValueError("a snapshot binding names a Project outside the Product Runtime")
        return ProductTaskSubmissionService(
            resources,
            snapshot_selector=snapshot_selector,
            runtime_head_reader=commands,
            expected_runtime_id=runtime_id,
            runtime_controller_factory=lambda execution_basis: _open_product_runtime_controller(
                state_root, runtime_id, execution_basis
            ),
            codex_verifier_factory=_codex_verifier_factory(resources),
            attempt_reconciler=lambda project, task, run, attempt, reason: (
                _reconcile_product_attempt(
                    state_root, runtime_id, project, task, run, attempt, reason
                )
            ),
        )
    except Exception as error:
        raise ProductTaskApiCompositionError(
            "existing Product API resources are unavailable or changed"
        ) from error


def _reconcile_product_attempt(
    state_root: Path,
    runtime_id: str,
    project_id: str,
    task_id: str,
    run_id: str,
    attempt_id: str,
    reason: str,
) -> Any:
    from agent_harness.runtime.product_attempt_reconciliation import reconcile_product_attempt

    return reconcile_product_attempt(
        state_root, runtime_id, project_id, task_id, run_id, attempt_id, reason
    )


def _codex_verifier_factory(resources: Any) -> VerifierFactory | None:
    """Compose the login check only when the owner's provider settings name a Codex binary."""
    settings = getattr(getattr(resources, "provider_runtime_observation", None), "settings", None)
    codex_binary = getattr(settings, "codex_binary", None)
    if not isinstance(codex_binary, Path):
        return None
    return make_verifier_factory(codex_binary)


def _open_product_runtime_controller(
    state_root: Path,
    runtime_id: str,
    execution_basis: Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"],
) -> _ProductRuntimeCommandController:
    """Select only the explicitly requested Product execution basis."""
    from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController

    composition = None
    if execution_basis == "CODEX_PROCESS_BOUND_V1":
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition

        composition = ProductLiveCodexComposition()
    return ProductRuntimeProcessController(state_root, runtime_id, _offline_composition=composition)


def _runtime_command_summary(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    command = record.command
    return {
        "command_id": command.command_id,
        "execution_basis": command.execution_basis,
        "operation": command.operation,
        "outcome": record.outcome,
        "target_generation": command.target_generation,
    }


def _unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503, "product_storage_unavailable", "the Product submission could not be recorded"
    )


def _projects_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503, "product_projects_unavailable", "the Product Projects are unavailable"
    )


def _runtime_status_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503,
        "product_runtime_status_unavailable",
        "the Product Runtime journal status is unavailable",
    )


def _detail_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503, "product_storage_unavailable", "the Product Task details are unavailable"
    )


def _artifact_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503, "product_artifact_unavailable", "the declared Product artifact is unavailable"
    )


def _resume_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503,
        "product_resume_unavailable",
        "the Product Task resume request could not be recorded",
    )


def _cancellation_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503,
        "product_cancellation_unavailable",
        "the Product Task cancellation request could not be recorded",
    )


def _review_busy() -> ProductTaskApiError:
    return ProductTaskApiError(
        409, "review_busy", "the Product Task is busy; retry the review request"
    )


def _review_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503,
        "product_review_unavailable",
        "the Product Task review could not be verified",
    )


def _review_report_unavailable() -> ProductTaskApiError:
    return ProductTaskApiError(
        503,
        "product_review_report_unavailable",
        "the current Product review report is unavailable",
    )


def _review_report_stale() -> ProductTaskApiError:
    return ProductTaskApiError(
        409,
        "product_review_target_changed",
        "the Product review target changed; reload the current report",
    )


def _review_record_matches(
    record: object, target: dict[str, Any], reference: ArtifactReference
) -> bool:
    return (
        isinstance(record, ArtifactRecord)
        and record.artifact_id == reference.artifact_id
        and record.scope == reference.scope
        and record.content_sha256 == target.get("sha256")
        and type(record.byte_count) is int
        and record.byte_count == target.get("byte_count")
        and record.media_type == target.get("media_type")
    )


def _safe_media_type(value: str | None) -> str:
    if value is None:
        return "application/octet-stream"
    if not isinstance(value, str) or not _MIME_TYPE.fullmatch(value):
        raise ValueError("artifact media type is unsafe for an HTTP header")
    return value


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _run_progress(stored: StoredExecutionBundle) -> dict[str, Any]:
    bundle = stored.bundle
    steps = bundle.steps[-32:]
    attempts: dict[str, list[tuple[int, AttemptRecord]]] = {step.step_id: [] for step in steps}
    counts = dict.fromkeys(attempts, 0)
    for attempt in bundle.attempts:
        selected = attempts.get(attempt.step_id)
        if selected is None:
            continue
        counts[attempt.step_id] += 1
        entry = (attempt.attempt_number, attempt)
        if len(selected) < 8:
            heapq.heappush(selected, entry)
        elif attempt.attempt_number > selected[0][0]:
            heapq.heapreplace(selected, entry)

    agents = {agent.agent_id: agent for agent in bundle.snapshot.agents}
    roles = {role.role_id: role.name for role in bundle.snapshot.roles}
    projected_steps = []
    for step in steps:
        agent = agents.get(step.agent_id) if step.agent_id is not None else None
        projected_steps.append(
            {
                "step_id": step.step_id,
                "state": step.state,
                "end_reason": step.end_reason,
                "role": roles[agent.role_id] if agent is not None else None,
                "agent": agent.name if agent is not None else None,
                "updated_at": _timestamp(step.updated_at),
                "attempt_count": counts[step.step_id],
                "attempts": [
                    {
                        "attempt_id": attempt.attempt_id,
                        "attempt_number": attempt.attempt_number,
                        "outcome": attempt.outcome,
                        "provider_id": attempt.provider_id,
                        "profile_id": attempt.profile_id,
                        "started_at": (
                            None if attempt.started_at is None else _timestamp(attempt.started_at)
                        ),
                        "finished_at": (
                            None if attempt.finished_at is None else _timestamp(attempt.finished_at)
                        ),
                    }
                    for _, attempt in sorted(attempts[step.step_id])
                ],
            }
        )
    return {
        "run_id": bundle.run.scope.run_id,
        "storage_revision": stored.storage_revision,
        "step_count": len(bundle.steps),
        "steps": projected_steps,
    }


def _artifact_summary(artifact: ArtifactRecord, category: str) -> dict[str, Any]:
    return {
        "artifact_id": artifact.artifact_id,
        "run_id": artifact.scope.run_id,
        "sha256": artifact.content_sha256,
        "byte_count": artifact.byte_count,
        "media_type": artifact.media_type,
        "created_at": _timestamp(artifact.created_at),
        "category": category,
    }


def _decode_task_page_cursor(token: str | None, project_id: str) -> TaskPageCursor | None:
    if token is None:
        return None
    if not isinstance(token, str) or not _CURSOR_TOKEN.fullmatch(token):
        raise ProductTaskApiError(400, "invalid_cursor", "the Task cursor is invalid")
    try:
        raw = base64.b64decode(
            token + "=" * ((-len(token)) % 4),
            altchars=b"-_",
            validate=True,
        )
        cursor = TaskPageCursor.model_validate_json(raw, strict=True)
        canonical_token = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
        if (
            raw != cursor.model_dump_json().encode("ascii")
            or canonical_token != token
            or cursor.project_id != project_id
        ):
            raise ValueError("Task cursor is not canonical or belongs to another Project")
        return cursor
    except (binascii.Error, UnicodeDecodeError, ValidationError, TypeError, ValueError) as error:
        raise ProductTaskApiError(400, "invalid_cursor", "the Task cursor is invalid") from error


def _encode_task_page_cursor(cursor: TaskPageCursor | None) -> str | None:
    if cursor is None:
        return None
    if not isinstance(cursor, TaskPageCursor):
        raise ValueError("Task cursor is invalid")
    try:
        raw = cursor.model_dump_json().encode("ascii")
    except (AttributeError, UnicodeEncodeError, TypeError, ValueError) as error:
        raise ValueError("Task cursor is invalid") from error
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _parse_task_list_query(request: Request) -> tuple[int, str | None]:
    raw_query = request.scope.get("query_string", b"")
    if not isinstance(raw_query, bytes) or len(raw_query) > 1024:
        raise ProductTaskApiError(400, "invalid_query", "the Task list query is invalid")
    parameters = request.query_params
    if set(parameters.keys()) - {"limit", "cursor"}:
        raise ProductTaskApiError(400, "invalid_query", "the Task list query is invalid")
    limit_values = parameters.getlist("limit")
    cursor_values = parameters.getlist("cursor")
    if len(limit_values) > 1 or len(cursor_values) > 1:
        raise ProductTaskApiError(400, "invalid_query", "the Task list query is invalid")
    page_size = _DEFAULT_TASK_PAGE_SIZE
    if limit_values:
        value = limit_values[0]
        if not value.isascii() or not value.isdigit() or len(value) > 3:
            raise ProductTaskApiError(
                400, "invalid_page_size", "the Task page size must be from 1 through 128"
            )
        page_size = int(value)
    if not 1 <= page_size <= _MAX_TASK_PAGE_SIZE:
        raise ProductTaskApiError(
            400, "invalid_page_size", "the Task page size must be from 1 through 128"
        )
    cursor = cursor_values[0] if cursor_values else None
    if cursor is not None and (not cursor or not _CURSOR_TOKEN.fullmatch(cursor)):
        raise ProductTaskApiError(400, "invalid_cursor", "the Task cursor is invalid")
    return page_size, cursor


def _parse_review_report_query(request: Request) -> tuple[str, str, str]:
    raw_query = request.scope.get("query_string", b"")
    if not isinstance(raw_query, bytes) or len(raw_query) > 1024:
        raise ProductTaskApiError(
            422, "invalid_request", "the Product review report selectors are invalid"
        )
    parameters = request.query_params
    keys = {"run_id", "artifact_id", "sha256"}
    if set(parameters.keys()) != keys:
        raise ProductTaskApiError(
            422, "invalid_request", "the Product review report selectors are invalid"
        )
    selected: list[str] = []
    for key in ("run_id", "artifact_id", "sha256"):
        values = parameters.getlist(key)
        if len(values) != 1:
            raise ProductTaskApiError(
                422, "invalid_request", "the Product review report selectors are invalid"
            )
        selected.append(values[0])
    return selected[0], selected[1], selected[2]


def install_product_api(app: FastAPI, service: ProductTaskSubmissionService | None) -> None:
    """Install additive Product routes; fixture service data remains separately namespaced."""
    app.state.product_task_submission_service = service
    router = APIRouter(prefix=f"{_API_PREFIX}/product", tags=["product-api"])

    def _service(request: Request) -> ProductTaskSubmissionService:
        selected: ProductTaskSubmissionService | None = (
            request.app.state.product_task_submission_service
        )
        if selected is None:
            raise ProductTaskApiError(
                503, "product_api_not_configured", "the Product Task API is not configured"
            )
        return selected

    @router.get(
        "/projects",
        summary="List bound Product Projects",
        description=(
            "Returns bounded identity metadata for Projects bound to the existing Product Runtime. "
            "Each Project is read independently, so the response is not an atomic cross-Project "
            "snapshot."
        ),
    )
    async def list_product_projects(request: Request) -> JSONResponse:
        projects = await run_in_threadpool(_service(request).list_projects)
        return JSONResponse(
            {"projects": [item.model_dump(mode="json") for item in projects]},
            headers={"Cache-Control": "no-store"},
        )

    @router.get(
        "/projects/{project_id}/context",
        summary="Read current Product Project submission context",
        description=(
            "Returns the exact server-selected snapshot and instruction layers for the requested "
            "current Project revision. It omits account profile data and credential bytes. The "
            "snapshot is recorded for a request when that request is queued; this read does not "
            "select an Agent or repin existing Tasks."
        ),
    )
    async def get_product_project_context(
        project_id: str, request: Request, revision: int
    ) -> JSONResponse:
        context = await run_in_threadpool(_service(request).project_context, project_id, revision)
        return JSONResponse(context.model_dump(mode="json"), headers={"Cache-Control": "no-store"})

    @router.get(
        "/runtime/status",
        summary="Read recorded Product Runtime lifecycle status",
        description=(
            "Returns the existing Product Runtime control journal head. Owner state is the last "
            "recorded lifecycle fact and may be stale with respect to operating system processes; "
            "this endpoint does not inspect process liveness."
        ),
    )
    async def get_product_runtime_status(request: Request) -> JSONResponse:
        status = await run_in_threadpool(_service(request).runtime_status)
        return JSONResponse(status, headers={"Cache-Control": "no-store"})

    async def _run_product_runtime_command(
        request: Request,
        response: Response,
        body: ProductRuntimeCommandBody,
        operation: Literal["START", "STOP"],
    ) -> dict[str, Any]:
        if body.command.operation != operation:
            raise ProductTaskApiError(
                422, "invalid_request", "the Runtime command operation does not match its route"
            )
        result = await run_in_threadpool(_service(request).runtime_command, body)
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.post(
        "/runtime/start",
        summary="Start the Product Runtime with an explicit execution basis",
        description=(
            "Starts the existing Product Runtime using the exact immutable command. The caller "
            "must explicitly select FIXED_FAKE_V1 or CODEX_PROCESS_BOUND_V1; the latter selects "
            "the pinned live Codex composition and may dispatch Tasks."
        ),
    )
    async def start_product_runtime(
        request: Request,
        response: Response,
        body: ProductRuntimeCommandBody,
    ) -> dict[str, Any]:
        return await _run_product_runtime_command(request, response, body, "START")

    @router.post(
        "/runtime/stop",
        summary="Stop the Product Runtime",
        description=(
            "Stops the generation named by the exact immutable command. The execution basis "
            "selects which existing controller composition verifies the command."
        ),
    )
    async def stop_product_runtime(
        request: Request,
        response: Response,
        body: ProductRuntimeCommandBody,
    ) -> dict[str, Any]:
        return await _run_product_runtime_command(request, response, body, "STOP")

    @router.get(
        "/codex/profiles",
        summary="Read Codex profile state",
        description=(
            "Read-only list of configured Codex profiles with their local credential eligibility "
            "record and honest quota and billing facts. It starts no process, makes no provider "
            "call, performs no account change and returns no credential bytes or auth file data."
        ),
    )
    async def get_codex_profiles(request: Request) -> JSONResponse:
        body = await run_in_threadpool(_service(request).codex_profiles)
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles",
        summary="Create a disabled Codex profile",
        description=(
            "Creates a disabled catalog profile with credit use off, no account hash, an empty "
            "Harness-owned home and an ABSENT credential record. The account is never accepted "
            "from the client. It starts no process and returns the terminal login command the "
            "owner runs."
        ),
        status_code=201,
    )
    async def create_codex_profile(
        request: Request, body: ProductCodexProfileCreateBody
    ) -> JSONResponse:
        result = await run_in_threadpool(
            _service(request).codex_profile_create, body.profile_id, body.display_name
        )
        return JSONResponse(result, status_code=201, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/observe",
        summary="Observe a Codex profile's local login file",
        description=(
            "Reconciles the profile's local credential record with auth.json metadata under the "
            "profile lock. It starts no process, makes no provider call and returns no file data."
        ),
    )
    async def observe_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(
            _service(request).codex_profile_action, profile_id, "observe"
        )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/verify",
        summary="Check a Codex profile's login",
        description=(
            "Runs the non-turn authentication check for one profile under its lock. It never "
            "starts a model turn. Refused when the check is not composed in this runtime."
        ),
    )
    async def verify_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(_service(request).codex_profile_action, profile_id, "verify")
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/login",
        summary="Show the terminal login command for a Codex profile",
        description=(
            "Returns the exact terminal command the owner runs to log in. This route starts no "
            "process and never receives or returns credentials."
        ),
    )
    async def login_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(_service(request).codex_profile_action, profile_id, "login")
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/disable",
        summary="Disable a Codex profile",
        description=(
            "Sets the catalog profile to disabled. Refused while the profile is in use, while the "
            "Product Runtime owner is active, or while a changed auth file is unreconciled."
        ),
    )
    async def disable_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(
            _service(request).codex_profile_action, profile_id, "disable"
        )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/remove",
        summary="Retire a Codex profile and remove its local auth file",
        description=(
            "Requires the Product Runtime owner to be stopped and the profile lock to be free. "
            "Durably retires this exact catalog profile before attempting safe removal of its "
            "Harness-owned auth.json. Retired profiles cannot be enabled or used by normal "
            "Product profile operations. Standalone observe/check commands can update the local "
            "credential record but cannot re-enable Product dispatch. The result reports "
            "incomplete local cleanup honestly. This does not revoke provider-side credentials "
            "or sessions."
        ),
    )
    async def remove_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(_service(request).codex_profile_action, profile_id, "remove")
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/enable",
        summary="Enable a disabled Codex profile",
        description=(
            "Sets a disabled catalog profile back to enabled. Refused unless its credential record "
            "is ELIGIBLE, and refused while the profile is in use, while the Product Runtime owner "
            "is active, or while a changed auth file is unreconciled. Credit use is never changed."
        ),
    )
    async def enable_codex_profile(request: Request, profile_id: str) -> JSONResponse:
        body = await run_in_threadpool(_service(request).codex_profile_action, profile_id, "enable")
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/codex/profiles/{profile_id}/credit-use",
        summary="Set a Codex profile's credit-use switch",
        description=(
            "Only turning credit use off is supported. Enabling it is refused because the Spending "
            "Guard that would enforce it is not implemented."
        ),
    )
    async def set_codex_profile_credit_use(
        request: Request, profile_id: str, body: ProductCodexCreditUseBody
    ) -> JSONResponse:
        result = await run_in_threadpool(
            _service(request).codex_profile_action,
            profile_id,
            "credit_use",
            allowed=body.allowed,
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.post("/projects/{project_id}/tasks")
    async def submit_product_task(
        request: Request, project_id: str, body: ProductTaskSubmissionBody
    ) -> JSONResponse:
        stored = await run_in_threadpool(_service(request).submit, project_id, body)
        receipt = stored.receipt
        response: dict[str, Any] = {
            "task": {
                "project_id": receipt.project_id,
                "task_id": receipt.task_id,
                "client_request_id": receipt.client_request_id,
                "snapshot_id": receipt.snapshot_id,
                "delivery_state": receipt.delivery_state,
                "task_state": None,
                "task_revision": receipt.task_revision,
                "initial_run_id": receipt.initial_run_id,
                "recorded_at": receipt.recorded_at.isoformat().replace("+00:00", "Z"),
            },
        }
        return JSONResponse(
            response,
            status_code=202,
            headers={"Cache-Control": "no-store"},
        )

    @router.get(
        "/projects/{project_id}/tasks",
        summary="List current Product Tasks",
        description=(
            "Returns one bounded page of current TaskStore heads for an existing Product Project. "
            "The opaque cursor is scoped to that Project. Pending submissions without a TaskStore "
            "record are not included."
        ),
        openapi_extra={
            "parameters": [
                {
                    "name": "limit",
                    "in": "query",
                    "required": False,
                    "schema": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": _MAX_TASK_PAGE_SIZE,
                        "default": _DEFAULT_TASK_PAGE_SIZE,
                    },
                },
                {
                    "name": "cursor",
                    "in": "query",
                    "required": False,
                    "schema": {"type": "string", "minLength": 1, "maxLength": 512},
                },
            ]
        },
    )
    async def list_product_tasks(request: Request, project_id: str) -> JSONResponse:
        page_size, cursor = _parse_task_list_query(request)
        page = await run_in_threadpool(
            _service(request).list_tasks,
            project_id,
            cursor=cursor,
            page_size=page_size,
        )
        tasks = [
            {
                "project_id": stored.task.project_id,
                "task_id": stored.task.task_id,
                **(
                    {"display_title": stored.task.display_title}
                    if stored.task.display_title is not None
                    else {}
                ),
                "task_state": stored.task.state,
                "task_revision": stored.storage_revision,
                "current_run_id": (
                    None if stored.current_run is None else stored.current_run.run_id
                ),
                "created_at": stored.task.created_at.isoformat().replace("+00:00", "Z"),
                "updated_at": stored.task.updated_at.isoformat().replace("+00:00", "Z"),
                "finished_at": (
                    None
                    if stored.task.finished_at is None
                    else stored.task.finished_at.isoformat().replace("+00:00", "Z")
                ),
            }
            for stored in page.items
        ]
        return JSONResponse(
            {
                "tasks": tasks,
                "next_cursor": _encode_task_page_cursor(page.next_cursor),
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get(
        "/projects/{project_id}/tasks/{task_id}",
        summary="Read one Product Task",
        description=(
            "Returns the exact current Product Task journal record, its exact current Run summary "
            "when retained history resolves, bounded recorded Step and Attempt metadata, and "
            "metadata for Task-declared artifacts. Artifact bytes and storage paths are never "
            "returned."
        ),
    )
    async def get_product_task(request: Request, project_id: str, task_id: str) -> JSONResponse:
        detail = await run_in_threadpool(_service(request).get_task, project_id, task_id)
        return JSONResponse(detail, headers={"Cache-Control": "no-store"})

    @router.get(
        "/projects/{project_id}/tasks/{task_id}/review-report",
        summary="Read the exact current Product review report",
        description=(
            "Returns a canonical published ProductChangeReport only when all supplied selectors "
            "match the Task's unchanged current review target. The report's head commit is a "
            "published commit identity; this read does not inspect current workspace state or "
            "assert correctness or continued review eligibility."
        ),
        openapi_extra={
            "parameters": [
                {"name": "run_id", "in": "query", "required": True, "schema": {"type": "string"}},
                {
                    "name": "artifact_id",
                    "in": "query",
                    "required": True,
                    "schema": {"type": "string"},
                },
                {
                    "name": "sha256",
                    "in": "query",
                    "required": True,
                    "schema": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                },
            ]
        },
    )
    async def get_product_review_report(
        request: Request, project_id: str, task_id: str
    ) -> JSONResponse:
        run_id, artifact_id, sha256 = _parse_review_report_query(request)
        body = await run_in_threadpool(
            _service(request).get_review_report,
            project_id,
            task_id,
            run_id,
            artifact_id,
            sha256,
        )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post(
        "/projects/{project_id}/tasks/{task_id}/drupal-rest-rollout",
        summary="Inspect Drupal REST removals in the published result",
        description=(
            "Explicit read-only committed-file check bound to the current verified review report "
            "and caller-supplied exact PR target commit. Does not inspect active site "
            "configuration, execute PHP checks, query Sonar, or persist the result."
        ),
    )
    async def inspect_product_drupal_rollout(
        request: Request, project_id: str, task_id: str, body: ProductDrupalRolloutBody
    ) -> JSONResponse:
        result = await run_in_threadpool(
            _service(request).inspect_drupal_rollout, project_id, task_id, body
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.get(
        "/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}",
        summary="Read a verified Product Task artifact",
        description=(
            "Returns bytes only for an artifact declared by the exact Product Task and only after "
            "its historical metadata and content digest verify. Range requests are not supported."
        ),
    )
    async def get_product_task_artifact(
        request: Request, project_id: str, task_id: str, artifact_id: str
    ) -> Response:
        content, record, media_type = await run_in_threadpool(
            _service(request).get_artifact, project_id, task_id, artifact_id
        )
        return Response(
            content=content,
            headers={
                "Content-Type": media_type,
                "Content-Length": str(len(content)),
                "X-Content-SHA256": record.content_sha256,
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'attachment; filename="{record.artifact_id}"',
            },
        )

    @router.post("/projects/{project_id}/tasks/{task_id}/attempts/{attempt_id}/reconcile")
    async def reconcile_product_task_attempt(
        request: Request, project_id: str, task_id: str, attempt_id: str
    ) -> JSONResponse:
        try:
            body = ProductAttemptReconcileBody.model_validate(await request.json())
        except Exception as error:
            raise ProductTaskApiError(
                422, "invalid_request", "the reconciliation request is invalid"
            ) from error
        result = await run_in_threadpool(
            _service(request).reconcile_attempt, project_id, task_id, attempt_id, body
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @router.post(
        "/projects/{project_id}/tasks/{task_id}/review",
        response_model=ProductTaskReviewResponseBody,
        summary="Record the local user's Product Task review",
        description=(
            "Records one decision against the exact result artifact ID and digest supplied by the "
            "operator. The server supplies the local operator identity and returns only after the "
            "Task journal, Run and closure evidence verify. This route never dispatches."
        ),
    )
    async def review_product_task(
        request: Request,
        response: Response,
        project_id: str,
        task_id: str,
        body: ProductTaskReviewBody,
    ) -> ProductTaskReviewResponseBody:
        receipt = await _service(request).review_task(project_id, task_id, body)
        response.headers["Cache-Control"] = "no-store"
        return receipt

    @router.post(
        "/projects/{project_id}/tasks/{task_id}/resume",
        status_code=202,
        response_model=ProductTaskResumeResponseBody,
        summary="Queue a Product Task resume request",
        description=(
            "Persists one scoped resume request for the Product Runtime owner. It does not recover "
            "or dispatch the Task; STOPPED and STOPPING requests wait for the next START."
        ),
    )
    async def resume_product_task(
        request: Request,
        response: Response,
        project_id: str,
        task_id: str,
        body: ProductTaskResumeBody,
    ) -> ProductTaskResumeResponseBody:
        stored = await run_in_threadpool(_service(request).resume_task, project_id, task_id, body)
        receipt = stored.receipt
        response.headers["Cache-Control"] = "no-store"
        return ProductTaskResumeResponseBody(
            resume=ProductTaskResumeReceiptBody(
                project_id=receipt.project_id,
                task_id=receipt.task_id,
                client_request_id=receipt.client_request_id,
                sequence=receipt.sequence,
                delivery_state=receipt.delivery_state,
                recorded_at=receipt.recorded_at,
            )
        )

    @router.post(
        "/projects/{project_id}/tasks/{task_id}/cancel",
        status_code=202,
        response_model=ProductTaskCancellationResponseBody,
        summary="Queue a Product Task cancellation request",
        description=(
            "Persists one scoped cancellation intent for the Product Runtime owner. The receipt "
            "confirms accepted intent only; it does not change Task state or report an outcome."
        ),
    )
    async def cancel_product_task(
        request: Request,
        response: Response,
        project_id: str,
        task_id: str,
        body: ProductTaskCancellationBody,
    ) -> ProductTaskCancellationResponseBody:
        stored = await run_in_threadpool(_service(request).cancel_task, project_id, task_id, body)
        receipt = stored.receipt
        response.headers["Cache-Control"] = "no-store"
        return ProductTaskCancellationResponseBody(
            cancellation=ProductTaskCancellationReceiptBody(
                project_id=receipt.project_id,
                task_id=receipt.task_id,
                client_request_id=receipt.client_request_id,
                sequence=receipt.sequence,
                request_status=receipt.request_status,
                recorded_at=receipt.recorded_at,
            )
        )

    app.include_router(router)

    @app.exception_handler(ProductTaskApiError)
    async def product_api_error(request: Request, error: ProductTaskApiError) -> JSONResponse:
        del request
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}},
            status_code=error.status,
            headers={"Cache-Control": "no-store"},
        )


__all__ = [
    "PinnedProductTaskSnapshotSelector",
    "ProductCodexCreditUseBody",
    "ProductCodexProfileCreateBody",
    "ProductProjectContextBody",
    "ProductTaskApiCompositionError",
    "ProductTaskApiError",
    "ProductTaskCancellationBody",
    "ProductTaskCancellationReceiptBody",
    "ProductTaskCancellationResponseBody",
    "ProductTaskReviewBody",
    "ProductTaskReviewReceiptBody",
    "ProductTaskReviewResponseBody",
    "ProductTaskResumeBody",
    "ProductTaskResumeReceiptBody",
    "ProductTaskResumeResponseBody",
    "ProductTaskSnapshotBinding",
    "ProductTaskSnapshotSelector",
    "ProductTaskSubmissionBody",
    "ProductTaskSubmissionService",
    "install_product_api",
    "open_existing_product_task_submission_service",
]
