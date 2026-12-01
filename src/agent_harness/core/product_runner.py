"""Library-level runner of one PRODUCT Task (M2-03d3a), driven by explicit calls.

`submit` creates the Task, its workspace and its Run; `run` advances it until it waits for the
user's review, waits for quota, needs a decision or closes; `record_review` stores the user's
decision and closes the Task. The stores are authoritative: every call re-derives what to do next
from them, so a call can be repeated after a failure. Restart recovery (M2-03d3b) lives in `run`:
an Attempt that never reached DISPATCHED is retired as "not started", and an interrupted one is
closed as UNKNOWN and reconciled only behind an injected process-boundary port. There is no daemon
or timer here (the Runtime owner calls `run` and `due_quota_waits`), and the Codex adapter wiring
is not part of this module.

Writes go through the accepted components only: the Task and execution journals, the invocation
store (journal order: register, mark dispatched, execute, record response), the PRODUCT
projection, the publication writers and the PRODUCT closure. The fixture projection and the
fixture closure are never called.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import fcntl
import functools
import hashlib
import inspect
import json
import logging
import os
import stat
import uuid
from collections.abc import Awaitable, Callable, Collection, Iterator, Sequence
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar, cast
from weakref import WeakKeyDictionary

from pydantic import ValidationError

from agent_harness.contracts import (
    AgentDefinition,
    ArtifactRecord,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProductTaskResumeRequest,
    ProviderExecutionRequest,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.evaluation import (
    ProductChangeReport,
    UserReviewPlan,
    UserReviewReport,
    encode_change_report,
    product_task_input_sha256,
)
from agent_harness.contracts.execution import AttemptReconciliation, ConfiningRule, TaskState
from agent_harness.core.drupal_rollout import DrupalRolloutReview, review_drupal_rest_removals
from agent_harness.core.product_closure import close_task_for_runner_kind, record_user_review
from agent_harness.core.product_dispatch import DispatchHandoffPort
from agent_harness.core.product_projection import (
    ProductProjection,
    RunDecision,
    StepDecision,
    end_product_run,
    project_product_attempt,
    reconcile_product_attempt,
)
from agent_harness.core.product_runner_bundle import (
    initial_bundle,
    with_attempt,
    with_cancelled_final_step,
    with_live_actions,
    with_retired_empty_step,
    with_step,
    with_unknown_attempt,
    write_request,
)
from agent_harness.core.product_runner_rules import (
    LimitCheck,
    attempts_of,
    build_instructions,
    containment_proven,
    failure_class,
    final_message,
    is_not_started,
    normalize_adapter_result,
    not_started_response,
    reset_hint,
    unjournaled_action_ids,
)
from agent_harness.core.product_runner_select import agent_permits, observe_quota, select_agent
from agent_harness.core.product_runner_types import (
    AdapterContext,
    AdapterFactory,
    BoundaryProof,
    CandidateAdmission,
    NoEligibleAgent,
    ProcessBoundary,
    ProcessBoundaryContext,
    ProcessBoundaryProofConsumerV2,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    ProcessBoundaryV2,
    ProductOwnerRequestPort,
    ProductProcessUseGatePort,
    ProductRunnerSettings,
    QuotaObservationFailure,
    QuotaObserver,
    QuotaReading,
    RecoveryOutcome,
    RunnerBlocked,
    RunnerBusy,
    RunnerConflict,
    RunnerOutcome,
    RunnerRefused,
    Selection,
    below_margin,
    is_eligible,
)
from agent_harness.core.product_runner_waits import (
    QuotaObservationRetry,
    QuotaObservationRetryRegistry,
    QuotaWait,
    QuotaWaitPage,
    QuotaWaitRegistry,
    plan_next_check,
)
from agent_harness.core.product_runner_workflow import ReviewerWorkflowMixin
from agent_harness.core.product_snapshot import require_product_snapshot
from agent_harness.core.publication import publish_result_artifact, publish_review_report
from agent_harness.core.workspaces import (
    WorkspaceError,
    WorkspaceManager,
    workspace_ref,
)
from agent_harness.providers.base import (
    ActionAuthorizer,
    DispatchAmbiguous,
    DispatchNotStarted,
    ProviderAdapter,
)
from agent_harness.providers.fake import FakeProviderAdapter
from agent_harness.runtime.product_owner_operation import (
    ProductOwnerOperationCoordinator,
    QuotaOwnerOperation,
    TaskOwnerOperation,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGateError
from agent_harness.state import (
    ArtifactContentStore,
    ConfigurationStore,
    ExecutionStore,
    ExecutionStoreConflict,
    ProductTaskCancellationStore,
    ProductTaskResumeAttemptBaseline,
    ProductTaskResumeBaseline,
    ProductTaskResumeClaim,
    ProductTaskResumeClaimEventDraft,
    ProductTaskResumeStore,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    SQLiteProviderInvocationStore,
    StorageError,
    StoredExecutionBundle,
    StoredProductTaskCancellation,
    StoredProductTaskResumeRequest,
    StoredTaskRecord,
    TaskKey,
    TaskPage,
    TaskPageCursor,
    TaskReferenceError,
    TaskStore,
    TaskStoreConflict,
    TaskWriteRequest,
    artifact_locator,
    validate_execution_write_receipt,
    validate_task_write_receipt,
)
from agent_harness.state.execution import ExecutionRunHistory, ExecutionWriteReceipt
from agent_harness.state.invocations import (
    InvocationActionJournal,
    InvocationSessionBindingJournal,
    LiveActionEntry,
    ProviderInvocationRecord,
    invocation_plan_digest,
)
from agent_harness.state.product_catalog import ProductCatalog
from agent_harness.state.tasks import (
    TaskHeadPage,
    TaskHeadSummary,
    TaskWriteReceipt,
    immutable_task_inputs,
    receipt_is_settled,
    unknown_outcome_action_ids,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass
class _DeferredCancellation:
    cancellation: asyncio.CancelledError | None = None


_DEFERRED_CANCELLATION: ContextVar[_DeferredCancellation | None] = ContextVar(
    "product_runner_deferred_cancellation", default=None
)


@dataclass(frozen=True, slots=True)
class _OwnerVisit:
    key: TaskKey
    task_lock: _ProductTaskLockCapability
    lease: _ProcessUseLease


_OWNER_VISIT: ContextVar[_OwnerVisit | None] = ContextVar(
    "product_runner_owner_visit", default=None
)


class _ProcessUseLease(Protocol):
    @property
    def generation(self) -> str: ...

    def admission(self, generation: str) -> AbstractAsyncContextManager[None]: ...


_TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_KNOWN_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_RUN_ID = "run.1"
_RESULT_ARTIFACT_ID = "artifact.result"
_REVIEW_ARTIFACT_ID = "artifact.review"
_JSON_MEDIA_TYPE = "application/json"
_MAX_TRANSITIONS_PER_CALL = 400
_ENCODING = "agent-harness-product-runner-v1"


@dataclass(frozen=True)
class _Next:
    """Result of one transition: stop with an outcome, or loop. `fresh_failure` names the
    Attempt that failed during this very call (the profile is excluded for this round only)."""

    outcome: RunnerOutcome | None = None
    fresh_failure: str | None = None
    process_boundary: Literal["NOT_REQUIRED", "PROVEN_EMPTY", "UNPROVEN"] = "NOT_REQUIRED"


@dataclass(frozen=True)
class ProductTaskResumeDeliveryResult:
    """Bounded result of one isolated Product Task resume visit."""

    status: Literal["DEFERRED", "RECOVERY_PARKED", "DELIVERED"]
    reason: (
        Literal[
            "REQUEST_NOT_QUEUED",
            "PRIOR_CLAIM_REQUIRES_RECONCILIATION",
            "PROCESS_USE_CLOSED",
        ]
        | None
    ) = None
    claim: ProductTaskResumeClaim | None = None


@dataclass(frozen=True)
class ProductTaskCancellationResult:
    """Journal-derived result of applying one retained cancellation intent."""

    status: Literal["DEFERRED", "RECOVERY_PARKED", "UNCHANGED", "CLOSED"]
    task_state: TaskState
    detail: str = ""


class _CancellationAdmissionClosed(Exception):
    """The generation stopped admitting a bounded cancellation write."""


@dataclass(frozen=True)
class ProductTaskResumeReconciliationResult:
    """Bounded result of reconciling one retained resume claim."""

    status: Literal["DEFERRED", "NO_DISPATCH", "DELIVERED", "UNRESOLVED"]
    reason: (
        Literal[
            "CLAIM_NOT_FOUND",
            "CLAIM_IDENTITY_MISMATCH",
            "CLAIM_NOT_ABANDONED",
            "PROCESS_USE_CLOSED",
            "REQUEST_NOT_QUEUED",
        ]
        | None
    ) = None
    claim: ProductTaskResumeClaim | None = None


@dataclass(frozen=True)
class _ResumeClaimEvidence:
    event_kind: Literal["NO_DISPATCH", "DELIVERED", "UNRESOLVED"]
    outcome: Literal[
        "PRE_DISPATCH_ABSENT",
        "PRE_DISPATCH_PLANNED",
        "VERIFIED_NOT_STARTED",
        "FORWARD_VISIT",
        "NO_OP",
        "DISPATCH_FENCED",
        "DISPATCH_AMBIGUOUS",
        "JOURNAL_UNAVAILABLE",
        "TASK_SCOPE_MISMATCH",
    ]
    payload: object
    task_revision: int | None = None
    run_scope: RunScope | None = None
    run_revision: int | None = None


class _ResumeClaimEvidenceFailure(Exception):
    def __init__(
        self,
        outcome: Literal["DISPATCH_AMBIGUOUS", "JOURNAL_UNAVAILABLE", "TASK_SCOPE_MISMATCH"],
    ) -> None:
        super().__init__(outcome)
        self.outcome = outcome


class ProductRunner(ReviewerWorkflowMixin):
    """Runs one PRODUCT Task at a time per Task id (a per-Task flock is the single writer)."""

    def __init__(
        self,
        *,
        state_root: Path,
        project_id: str,
        role_id: str,
        configuration_store: ConfigurationStore,
        execution_store: ExecutionStore,
        invocation_store: SQLiteProviderInvocationStore,
        content_store: ArtifactContentStore,
        task_store: TaskStore,
        catalog: ProductCatalog,
        workspaces: WorkspaceManager,
        adapter_factory: AdapterFactory,
        quota_observer: QuotaObserver,
        candidate_admission: CandidateAdmission | None = None,
        settings: ProductRunnerSettings | None = None,
        authorizer: ActionAuthorizer | None = None,
        clock: Callable[[], datetime] | None = None,
        process_boundary: ProcessBoundary | None = None,
        process_boundary_v2: ProcessBoundaryV2 | None = None,
        process_boundary_context: ProcessBoundaryContext | None = None,
        process_boundary_proof_consumer_v2: ProcessBoundaryProofConsumerV2 | None = None,
        automatic_fixed_fake_boundary: bool = False,
        dispatch_handoff: DispatchHandoffPort | None = None,
        dispatch_generation: str | None = None,
        process_use_gate: ProductProcessUseGatePort | None = None,
        process_use_generation: str | None = None,
        owner_operation_coordinator: ProductOwnerOperationCoordinator | None = None,
        existing_only_directories: bool = False,
    ) -> None:
        if not isinstance(state_root, Path) or not state_root.is_absolute():
            raise RunnerRefused("state_root must be an absolute Path")
        if not state_root.is_dir():
            raise RunnerRefused("state_root must be an existing directory")
        if type(existing_only_directories) is not bool:
            raise RunnerRefused("existing_only_directories must be a bool")
        if type(automatic_fixed_fake_boundary) is not bool:
            raise RunnerRefused("automatic_fixed_fake_boundary must be a bool")
        if (process_boundary_v2 is None) != (process_boundary_context is None):
            raise RunnerRefused(
                "process_boundary_v2 and process_boundary_context must be configured together"
            )
        if process_boundary_proof_consumer_v2 is not None and process_boundary_v2 is None:
            raise RunnerRefused("typed proof consumption requires a typed process boundary")
        self._project_id = project_id
        self._role_id = role_id
        self._config = configuration_store
        self._execution = execution_store
        self._invocations = invocation_store
        self._content = content_store
        self._tasks = task_store
        self._catalog = catalog
        self._workspaces = workspaces
        self._adapter_factory = adapter_factory
        self._observer = quota_observer
        self._candidate_admission = candidate_admission
        self._settings = settings if settings is not None else ProductRunnerSettings()
        self._authorizer = authorizer
        self._clock = clock
        self._boundary = process_boundary
        self._boundary_v2 = process_boundary_v2
        self._boundary_context = process_boundary_context
        self._boundary_proof_consumer_v2 = process_boundary_proof_consumer_v2
        self._automatic_fixed_fake_boundary = automatic_fixed_fake_boundary
        if (dispatch_handoff is None) != (dispatch_generation is None):
            raise RunnerRefused(
                "dispatch_handoff and dispatch_generation must be configured together"
            )
        if dispatch_generation is not None and not dispatch_generation:
            raise RunnerRefused("dispatch_generation must be non-empty")
        if (process_use_gate is None) != (process_use_generation is None):
            raise RunnerRefused("process-use gate and generation must be configured together")
        if process_use_generation is not None:
            if not process_use_generation or process_use_gate is None:
                raise RunnerRefused("process-use generation must be non-empty")
            if process_use_gate.generation != process_use_generation:
                raise RunnerRefused("process-use generation does not match its gate")
        if process_boundary_proof_consumer_v2 is not None and (
            process_use_gate is None or process_use_generation is None
        ):
            raise RunnerRefused("typed proof consumption requires a generation process-use lease")
        self._dispatch_handoff = dispatch_handoff
        self._dispatch_generation = dispatch_generation
        self._process_use_gate = process_use_gate
        self._process_use_generation = process_use_generation
        if owner_operation_coordinator is not None and not isinstance(
            owner_operation_coordinator, ProductOwnerOperationCoordinator
        ):
            raise RunnerRefused("owner operation coordinator has an unsupported type")
        if owner_operation_coordinator is not None and process_use_generation is None:
            raise RunnerRefused("owner operation coordination requires a generation lease")
        if owner_operation_coordinator is not None and (
            owner_operation_coordinator.generation != process_use_generation
        ):
            raise RunnerRefused("owner operation coordinator belongs to another generation")
        self._owner_operation_coordinator = owner_operation_coordinator
        self._existing_only_directories = existing_only_directories
        self._lock_dir = state_root / "runner-locks"
        if existing_only_directories:
            _require_existing_private_directory(self._lock_dir)
        else:
            self._lock_dir.mkdir(mode=0o700, exist_ok=True)
        self._waits = QuotaWaitRegistry(
            state_root / "runner-quota-waits",
            existing_only=existing_only_directories,
        )
        self._observation_retries = QuotaObservationRetryRegistry(
            state_root / "runner-quota-observation-retries",
            existing_only=existing_only_directories,
        )
        self._cancellation_parked: dict[tuple[str, str], str] = {}

    # ---- public API ---------------------------------------------------------------------

    @property
    def project_id(self) -> str:
        """The immutable Project identity bound to this runner instance."""
        return self._project_id

    @property
    def role_id(self) -> str:
        """The immutable PRODUCT Role identity bound to this runner instance."""
        return self._role_id

    async def submit(
        self,
        *,
        task_id: str,
        goal: str,
        display_title: str | None = None,
        acceptance_criteria: Sequence[str],
        snapshot_id: str,
        constraints: Sequence[str] = (),
    ) -> TaskKey:
        """Create the PRODUCT Task, its workspace and its Run; repeating it finishes the rest.

        The user review plan is pinned when the Task is created. At least one acceptance
        criterion is required. The Task starts RUNNING with a Run that has no Step yet; the
        first `run` call selects an Agent through the quota gate.
        """
        criteria = tuple(acceptance_criteria)
        if not criteria or any(not isinstance(item, str) or not item.strip() for item in criteria):
            raise RunnerRefused("a product Task needs at least one non-blank acceptance criterion")
        if isinstance(display_title, str):
            display_title = display_title.strip()
        snapshot = await self._call(self._config.get_snapshot, self._project_id, snapshot_id)
        if snapshot is None:
            raise RunnerRefused("the configuration snapshot does not exist")
        if snapshot.project.workspace_ref != self._settings.task_workspace_ref:
            raise RunnerRefused("the snapshot workspace_ref is not the Task workspace reference")
        self._role_revision(snapshot)
        key = TaskKey(project_id=self._project_id, task_id=task_id)
        scope = RunScope(project_id=self._project_id, task_id=task_id, run_id=_RUN_ID)
        with self._lock(key):
            head = await self._call(self._tasks.get_task, key)
            if head is None:
                now = self._now()
                try:
                    pending = TaskRecord(
                        project_id=self._project_id,
                        task_id=task_id,
                        snapshot_id=snapshot_id,
                        goal=goal,
                        display_title=display_title,
                        constraints=tuple(constraints),
                        acceptance_criteria=criteria,
                        state="PENDING",
                        created_at=now,
                        updated_at=now,
                        runner_kind="PRODUCT",
                    )
                except (ValidationError, ValueError) as error:
                    raise RunnerRefused("the Task inputs are not valid") from error
                pin = UserReviewPlan(
                    task_input_sha256=product_task_input_sha256(pending)
                ).plan_sha256
                request = TaskWriteRequest(
                    write_id=self._digest_id("ts", {"key": key.model_dump(mode="json")}),
                    task=pending,
                    evaluation_plan_sha256=pin,
                    reason="Product Task submitted.",
                )
                head = await self._write_task(request)
            else:
                self._require_same_submission(
                    head, goal, display_title, tuple(constraints), criteria, snapshot_id
                )
            await self._call(self._workspaces.create, task_id)
            if await self._call(self._execution.get_run_bundle, scope) is None:
                bundle = initial_bundle(snapshot, head.task, scope, self._now())
                await self._write_bundle(scope, None, bundle)
            if head.task.state == "PENDING":
                await self._set_task_state(head, "RUNNING", "Product Task started.", scope=scope)
        return key

    async def run(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome:
        """Advance the Task until the review, a terminal state, a quota wait or recovery.

        Safe to repeat: after WAITING_FOR_QUOTA it is also the resume call. A stored review
        decision never dispatches (Steps and Attempts are never added after it).
        """
        with self._lock(key) as task_lock:
            return await self._with_process_use(
                key,
                task_lock,
                lambda lease: self._run_locked(key, cancellation, lease),
                lambda: self._closed_runner_outcome(key),
            )

    async def cancel_task(
        self,
        request: StoredProductTaskCancellation,
        key: TaskKey,
        cancellation_store: ProductTaskCancellationStore,
        *,
        owner_generation: int,
    ) -> ProductTaskCancellationResult:
        """Apply one retained cancellation intent under the active owner Task lock and lease."""
        if type(request) is not StoredProductTaskCancellation or type(key) is not TaskKey:
            raise RunnerRefused("cancellation requires an exact stored request and TaskKey")
        key = self._validated_key(key)
        body = request.request
        if (
            key.project_id != self._project_id
            or body.project_id != key.project_id
            or body.task_id != key.task_id
            or request.receipt.project_id != key.project_id
            or request.receipt.task_id != key.task_id
            or request.receipt.request_status != "REQUESTED"
        ):
            raise RunnerRefused("cancellation request is outside this Product Task scope")
        if cancellation_store is None or not callable(
            getattr(cancellation_store, "get_by_identity", None)
        ):
            raise RunnerRefused("cancellation requires an existing request store")
        generation = self._process_use_generation
        if (
            self._process_use_gate is None
            or generation is None
            or type(owner_generation) is not int
            or owner_generation < 1
            or generation != str(owner_generation)
        ):
            return ProductTaskCancellationResult(
                status="DEFERRED",
                task_state=(await self._head(key)).task.state,
                detail="active owner process-use admission is unavailable",
            )

        parked_key = (key.project_id, key.task_id)
        with self._lock(key) as task_lock:

            async def apply(lease: _ProcessUseLease | None) -> ProductTaskCancellationResult:
                if lease is None:
                    return ProductTaskCancellationResult(
                        status="DEFERRED",
                        task_state=(await self._head(key)).task.state,
                        detail="generation process-use admission is closed",
                    )
                if lease.generation != generation:
                    raise RunnerRefused("cancellation lease belongs to another generation")
                task_lock.revalidate(key)
                retained = await self._call(
                    cancellation_store.get_by_identity,
                    body.project_id,
                    body.task_id,
                    body.client_request_id,
                )
                if retained != request:
                    raise RunnerConflict("the exact retained cancellation request is unavailable")
                head = await self._head(key)
                if head.task.runner_kind != "PRODUCT":
                    raise RunnerRefused("only PRODUCT Tasks accept cancellation delivery")
                if head.task.state in _TERMINAL:
                    self._cancellation_parked.pop(parked_key, None)
                    return ProductTaskCancellationResult(
                        status="UNCHANGED", task_state=head.task.state
                    )
                try:
                    return await self._cancel_task_locked(
                        key,
                        head,
                        lease,
                        generation,
                        parked_key,
                        body.client_request_id,
                    )
                except _CancellationAdmissionClosed:
                    latest = await self._head(key)
                    return ProductTaskCancellationResult(
                        status="DEFERRED",
                        task_state=latest.task.state,
                        detail="generation process-use admission closed during cancellation",
                    )

            async def closed() -> ProductTaskCancellationResult:
                head = await self._head(key)
                return ProductTaskCancellationResult(
                    status="DEFERRED",
                    task_state=head.task.state,
                    detail="generation process-use admission is closed",
                )

            return await self._with_process_use(key, task_lock, apply, closed)

    async def _cancel_task_locked(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        lease: _ProcessUseLease,
        generation: str,
        parked_key: tuple[str, str],
        request_id: str,
    ) -> ProductTaskCancellationResult:
        if head.task.state == "PENDING" and head.current_run is None:
            return await self._cancel_unstarted_task(
                key, head, lease, generation, parked_key, request_id
            )
        if head.current_run is None:
            raise RunnerConflict("a started Product Task has no selected Run")

        if head.review is not None:
            result = await self._finish_review(key, admission=(lease, generation))
            self._cancellation_parked.pop(parked_key, None)
            return ProductTaskCancellationResult(
                status="CLOSED",
                task_state=result.task_state,
                detail="retained review decision completed before cancellation",
            )

        basis = await self._product_cancellation_basis(key)
        previous_basis = self._cancellation_parked.get(parked_key)
        if previous_basis is not None and previous_basis == basis:
            return ProductTaskCancellationResult(
                status="UNCHANGED",
                task_state=head.task.state,
                detail="cancellation recovery facts have not changed",
            )
        self._cancellation_parked.pop(parked_key, None)

        settled = await self._settle_cancellation_attempts(key, head.current_run, lease, generation)
        if not settled:
            latest = await self._head(key)
            if latest.task.state != "RECOVERING":
                latest = await self._admitted(
                    lease,
                    generation,
                    lambda: self._set_task_state(
                        latest,
                        "RECOVERING",
                        "Cancellation is parked until its Attempt outcome is known.",
                    ),
                )
            self._cancellation_parked[parked_key] = await self._product_cancellation_basis(key)
            return ProductTaskCancellationResult(
                status="RECOVERY_PARKED",
                task_state=latest.task.state,
                detail="an Attempt or process outcome remains unresolved",
            )

        head = await self._head(key)
        if head.task.state in _TERMINAL:
            return ProductTaskCancellationResult(status="UNCHANGED", task_state=head.task.state)
        if head.review is not None:
            result = await self._finish_review(key, admission=(lease, generation))
            self._cancellation_parked.pop(parked_key, None)
            return ProductTaskCancellationResult(
                status="CLOSED",
                task_state=result.task_state,
                detail="retained review decision completed before cancellation",
            )

        if head.task.state in {
            "PENDING",
            "WAITING_FOR_QUOTA",
            "WAITING_FOR_APPROVAL",
            "RECOVERING",
        }:
            head = await self._admitted(
                lease,
                generation,
                lambda: self._set_task_state(
                    head, "RUNNING", "Applying a retained Task cancellation."
                ),
            )
        scope = head.current_run
        if scope is None:
            raise RunnerConflict("a non-PENDING Product Task has no selected Run")
        stored = await self._bundle(scope)
        bundle = stored.bundle
        if self._workflow_enabled(bundle.snapshot):
            await self._admitted(
                lease,
                generation,
                lambda: self._reconcile_workflow_artifacts_for_cancellation(key, head, stored),
            )
            head = await self._head(key)
        if bundle.run.state in _TERMINAL:
            if bundle.run.state == "COMPLETED" and head.review is None:
                raise RunnerConflict("a COMPLETED Run has no retained review decision")
            result = await self._admitted(lease, generation, lambda: self._close(key, head))
            self._cancellation_parked.pop(parked_key, None)
            return ProductTaskCancellationResult(status="CLOSED", task_state=result.task_state)

        if any(item.outcome not in _KNOWN_OUTCOMES for item in bundle.attempts):
            latest = await self._head(key)
            self._cancellation_parked[parked_key] = await self._product_cancellation_basis(key)
            return ProductTaskCancellationResult(
                status="RECOVERY_PARKED",
                task_state=latest.task.state,
                detail="an Attempt remains unresolved after recovery",
            )
        if bundle.steps:
            final_step = bundle.steps[-1]
            if final_step.state != "CANCELLED":
                final_attempts = attempts_of(bundle, final_step.step_id)
                if final_step.state in {"PENDING", "RUNNING"} and final_attempts:
                    await self._admitted(
                        lease,
                        generation,
                        lambda: self._project(
                            scope,
                            final_attempts[-1].attempt_id,
                            StepDecision(kind="CANCEL"),
                        ),
                    )
                else:
                    target = with_cancelled_final_step(
                        bundle, step_id=final_step.step_id, now=self._now()
                    )
                    await self._admitted(
                        lease,
                        generation,
                        lambda: self._write_bundle(scope, stored.storage_revision, target),
                    )

        current = await self._bundle(scope)
        if any(step.state not in _TERMINAL for step in current.bundle.steps):
            raise RunnerConflict("cancellation left a nonterminal Step")
        if any(attempt.outcome not in _KNOWN_OUTCOMES for attempt in current.bundle.attempts):
            latest = await self._head(key)
            self._cancellation_parked[parked_key] = await self._product_cancellation_basis(key)
            return ProductTaskCancellationResult(
                status="RECOVERY_PARKED",
                task_state=latest.task.state,
                detail="cancellation facts contain an unresolved Attempt",
            )
        await self._admitted(
            lease,
            generation,
            lambda: self._call(
                end_product_run,
                scope,
                RunDecision(state="CANCELLED", decided_at=self._now()),
                execution_store=self._execution,
                task_store=self._tasks,
            ),
        )
        result = await self._admitted(lease, generation, lambda: self._close_latest(key))
        self._cancellation_parked.pop(parked_key, None)
        return ProductTaskCancellationResult(status="CLOSED", task_state=result.task_state)

    async def _settle_cancellation_attempts(
        self,
        key: TaskKey,
        scope: RunScope,
        lease: _ProcessUseLease,
        generation: str,
    ) -> bool:
        """Settle only provably undispatched or receipt-complete Attempts before cancellation."""
        stored = await self._bundle(scope)
        for attempt in stored.bundle.attempts:
            if attempt.outcome in _KNOWN_OUTCOMES:
                continue
            if attempt.outcome == "UNKNOWN":
                return False
            invocation = await self._invocation(scope, attempt.attempt_id)
            if invocation is None or invocation.phase == "PLANNED":
                head = await self._head(key)
                step = await self._retire_undispatched(
                    key,
                    head,
                    stored.bundle,
                    attempt,
                    invocation,
                    lease,
                    admission=(lease, generation),
                )
                if step.outcome is not None and step.outcome.status == "RECOVERING":
                    return False
                stored = await self._bundle(scope)
                continue
            if invocation.receipt is None or not receipt_is_settled(invocation):
                return False
            await self._sync_live_actions(
                scope,
                attempt.attempt_id,
                invocation,
                admission=(lease, generation),
            )
            await self._admitted(
                lease,
                generation,
                lambda: self._project(scope, attempt.attempt_id, StepDecision(kind="CANCEL")),
            )
            stored = await self._bundle(scope)
        return all(item.outcome in _KNOWN_OUTCOMES for item in stored.bundle.attempts)

    async def _cancel_unstarted_task(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        lease: _ProcessUseLease,
        generation: str,
        parked_key: tuple[str, str],
        request_id: str,
    ) -> ProductTaskCancellationResult:
        stamp = max(self._now(), head.task.updated_at)
        data = head.task.model_dump(mode="python")
        data.update(state="CANCELLED", updated_at=stamp, finished_at=stamp)
        task = TaskRecord.model_validate(data)
        request = TaskWriteRequest(
            write_id=self._digest_id(
                "tc",
                {
                    "key": key.model_dump(mode="json"),
                    "request_id": request_id,
                    "expected_revision": head.storage_revision,
                },
            ),
            task=task,
            current_run=None,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Product Task cancelled before Run creation.",
            expected_revision=head.storage_revision,
            review=head.review,
        )
        stored = await self._admitted(lease, generation, lambda: self._write_task(request))
        self._cancellation_parked.pop(parked_key, None)
        return ProductTaskCancellationResult(status="CLOSED", task_state=stored.task.state)

    async def _product_cancellation_basis(self, key: TaskKey) -> str:
        head = await self._head(key)
        payload: dict[str, Any] = {
            "task_revision": head.storage_revision,
            "task": head.task.model_dump(mode="json", warnings=False),
            "review": None if head.review is None else head.review.model_dump(mode="json"),
        }
        if head.current_run is None:
            payload.update(run_scope=None, run_revision=None, attempts=[])
        else:
            stored = await self._bundle(head.current_run)
            bundle = stored.bundle
            attempts: list[dict[str, Any]] = []
            for attempt in bundle.attempts:
                invocation = await self._invocation(bundle.run.scope, attempt.attempt_id)
                live_entries = (
                    ()
                    if invocation is None
                    else await self._live_entries(bundle.run.scope, attempt.attempt_id, invocation)
                )
                proof: dict[str, Any] | None = None
                if attempt.outcome not in _KNOWN_OUTCOMES:
                    if self._boundary_v2 is not None:
                        observed_v2 = await self._prove_boundary_v2(
                            bundle.run.scope, attempt, invocation
                        )
                        if observed_v2 is not None:
                            proof = {
                                "empty": observed_v2.empty,
                                "process_use_id": observed_v2.process_use_id,
                                "unit_name": observed_v2.unit_name,
                                "detail": observed_v2.detail,
                            }
                    elif self._boundary is not None:
                        observed_legacy = await self._prove_boundary(attempt.profile_id)
                        if observed_legacy is not None:
                            proof = {
                                "empty": observed_legacy.empty,
                                "detail": observed_legacy.detail,
                            }
                attempts.append(
                    {
                        "attempt": attempt.model_dump(mode="json", warnings=False),
                        "invocation": (
                            None
                            if invocation is None
                            else invocation.model_dump(mode="json", warnings=False)
                        ),
                        "live_actions": [
                            item.model_dump(mode="json", warnings=False) for item in live_entries
                        ],
                        "process_boundary": proof,
                    }
                )
            payload.update(
                run_scope=head.current_run.model_dump(mode="json", warnings=False),
                run_revision=stored.storage_revision,
                bundle=bundle.model_dump(mode="json", warnings=False),
                attempts=attempts,
            )
        encoded = json.dumps(
            payload, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()

    async def _admitted(
        self,
        lease: _ProcessUseLease,
        generation: str,
        operation: Callable[[], Awaitable[T]],
    ) -> T:
        try:
            async with lease.admission(generation):
                return await self._run_deferred_cancellation_phase(operation())
        except ProductProcessUseGateError as error:
            raise _CancellationAdmissionClosed from error

    async def recover(self, key: TaskKey) -> RecoveryOutcome:
        """Resolve only existing interrupted facts and never start another Attempt.

        READY means the Task has no unresolved Attempt facts, so a later `run` call may make
        forward progress. Recovery that needs user input or a proven process boundary remains
        RECOVERING. This method never constructs or calls a provider adapter.
        """
        with self._lock(key) as task_lock:

            async def recover(lease: _ProcessUseLease | None) -> RecoveryOutcome:
                task_lock.revalidate(key)
                if self._workspaces.has_product_identity_bindings:
                    await self._call(self._workspaces.validate_binding, key.task_id)
                return await self._recover_only_locked(key, lease)

            return await self._with_process_use(
                key,
                task_lock,
                recover,
                lambda: self._closed_recovery_outcome(key),
            )

    async def deliver_resume_request(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
        cancellation: asyncio.Event | None = None,
    ) -> ProductTaskResumeDeliveryResult:
        """Recover then deliver one new queued resume under one Task lock and lease.

        The owner reconciler handles a retained prior claim on an earlier turn and invokes this
        method only after durable `NO_DISPATCH` evidence permits forward delivery.
        """
        if type(request) is not StoredProductTaskResumeRequest or type(key) is not TaskKey:
            raise RunnerRefused("resume delivery requires exact stored request and TaskKey values")
        if (
            not isinstance(runtime_id, str)
            or not runtime_id
            or type(owner_generation) is not int
            or owner_generation < 1
        ):
            raise RunnerRefused("resume delivery owner identity is invalid")
        key = self._validated_key(key)
        self._validate_resume_identity(request, key)
        if resume_store is None:
            raise RunnerRefused("resume delivery requires an existing request store")
        generation = self._process_use_generation
        if self._process_use_gate is None or generation is None:
            return ProductTaskResumeDeliveryResult(status="DEFERRED", reason="PROCESS_USE_CLOSED")
        if generation != str(owner_generation):
            raise RunnerRefused("resume owner generation does not match the process-use lease")

        with self._lock(key) as task_lock:

            async def visit(lease: _ProcessUseLease | None) -> ProductTaskResumeDeliveryResult:
                if lease is None:
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED"
                    )
                task_lock.revalidate(key)
                retained = self._require_queued_resume(resume_store, request)
                if retained is None:
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED", reason="REQUEST_NOT_QUEUED"
                    )
                prior_claim = self._latest_resume_claim(resume_store, retained)
                if prior_claim is not None and prior_claim.latest_event_kind != "NO_DISPATCH":
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED",
                        reason="PRIOR_CLAIM_REQUIRES_RECONCILIATION",
                    )
                if self._workspaces.has_product_identity_bindings:
                    await self._call(self._workspaces.validate_binding, key.task_id)

                recovery = await self._recover_only_locked(key, lease)
                baseline = await self._resume_baseline(key, expected_task_state=recovery.task_state)
                claim_id = self._digest_id(
                    "rc",
                    {
                        "project_id": key.project_id,
                        "task_id": key.task_id,
                        "client_request_id": request.request.client_request_id,
                        "runtime_id": runtime_id,
                        "generation": owner_generation,
                        "previous_claim_id": (
                            None if prior_claim is None else prior_claim.claim_id
                        ),
                        "baseline": baseline.model_dump(mode="json", warnings=False),
                    },
                )
                now = self._now()
                if recovery.status == "RECOVERING":
                    evidence = self._resume_evidence_digest(
                        {"kind": "RECOVERY_PARKED", "baseline": baseline.model_dump(mode="json")}
                    )
                    event = ProductTaskResumeClaimEventDraft(
                        event_id=self._digest_id(
                            "re",
                            {"claim_id": claim_id, "kind": "RECOVERY_PARKED"},
                        ),
                        event_kind="DELIVERED",
                        recorded_at=now,
                        outcome="RECOVERY_PARKED",
                        task_revision=baseline.task_revision,
                        run_scope=baseline.run_scope,
                        run_revision=baseline.run_revision,
                        evidence_sha256=evidence,
                    )
                    try:
                        self._require_resume_lease(lease, generation, owner_generation)
                        async with lease.admission(generation):
                            claim = resume_store.record_recovery_delivery(
                                key.project_id,
                                key.task_id,
                                request.request.client_request_id,
                                claim_id=claim_id,
                                runtime_id=runtime_id,
                                generation=owner_generation,
                                baseline=baseline,
                                event=event,
                            )
                    except ProductProcessUseGateError:
                        return ProductTaskResumeDeliveryResult(
                            status="DEFERRED", reason="PROCESS_USE_CLOSED"
                        )
                    return ProductTaskResumeDeliveryResult(status="RECOVERY_PARKED", claim=claim)

                try:
                    self._require_resume_lease(lease, generation, owner_generation)
                    async with lease.admission(generation):
                        resume_store.admit_claim(
                            key.project_id,
                            key.task_id,
                            request.request.client_request_id,
                            claim_id=claim_id,
                            runtime_id=runtime_id,
                            generation=owner_generation,
                            baseline=baseline,
                        )
                except ProductProcessUseGateError:
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED"
                    )

                outcome = await self._run_locked(key, cancellation, lease)
                if outcome.status in {"RECOVERING", "DISPATCH_FENCED"}:
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED",
                        reason="PRIOR_CLAIM_REQUIRES_RECONCILIATION",
                    )
                final_baseline = await self._resume_baseline(
                    key, expected_task_state=outcome.task_state
                )
                evidence = self._resume_evidence_digest(
                    {
                        "kind": "DELIVERED",
                        "outcome": outcome.status,
                        "task_state": outcome.task_state,
                        "baseline": baseline.model_dump(mode="json", warnings=False),
                        "final": final_baseline.model_dump(mode="json", warnings=False),
                    }
                )
                terminal = ProductTaskResumeClaimEventDraft(
                    event_id=self._digest_id("re", {"claim_id": claim_id, "kind": "DELIVERED"}),
                    event_kind="DELIVERED",
                    recorded_at=self._now(),
                    outcome="NO_OP" if outcome.status == "CLOSED" else "FORWARD_VISIT",
                    task_revision=final_baseline.task_revision,
                    run_scope=final_baseline.run_scope,
                    run_revision=final_baseline.run_revision,
                    evidence_sha256=evidence,
                )
                try:
                    self._require_resume_lease(lease, generation, owner_generation)
                    async with lease.admission(generation):
                        claim = resume_store.record_claim_event(
                            key.project_id,
                            key.task_id,
                            request.request.client_request_id,
                            claim_id,
                            terminal,
                        )
                except ProductProcessUseGateError:
                    return ProductTaskResumeDeliveryResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED"
                    )
                return ProductTaskResumeDeliveryResult(status="DELIVERED", claim=claim)

            async def closed() -> ProductTaskResumeDeliveryResult:
                return ProductTaskResumeDeliveryResult(
                    status="DEFERRED", reason="PROCESS_USE_CLOSED"
                )

            return await self._with_process_use(
                key,
                task_lock,
                visit,
                closed,
            )

    async def reconcile_resume_claim(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
        _allow_current_terminal_claim: bool = False,
    ) -> ProductTaskResumeReconciliationResult:
        """Reconcile one exact earlier-generation ADMITTED claim without forward work."""
        if type(request) is not StoredProductTaskResumeRequest or type(key) is not TaskKey:
            raise RunnerRefused(
                "resume reconciliation requires exact stored request and TaskKey values"
            )
        if (
            not isinstance(runtime_id, str)
            or not runtime_id
            or type(owner_generation) is not int
            or owner_generation < 1
            or type(_allow_current_terminal_claim) is not bool
        ):
            raise RunnerRefused("resume reconciliation owner identity is invalid")
        key = self._validated_key(key)
        body = request.request
        if (
            type(body) is not ProductTaskResumeRequest
            or body.project_id != key.project_id
            or body.task_id != key.task_id
            or key.project_id != self._project_id
        ):
            raise RunnerRefused("resume request is outside this PRODUCT Task scope")
        if resume_store is None:
            raise RunnerRefused("resume reconciliation requires an existing request store")
        generation = self._process_use_generation
        if self._process_use_gate is None or generation is None:
            return ProductTaskResumeReconciliationResult(
                status="DEFERRED", reason="PROCESS_USE_CLOSED"
            )
        if generation != str(owner_generation):
            raise RunnerRefused("resume owner generation does not match the process-use lease")

        with self._lock(key) as task_lock:

            async def visit(
                lease: _ProcessUseLease | None,
            ) -> ProductTaskResumeReconciliationResult:
                if lease is None:
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED"
                    )
                task_lock.revalidate(key)
                retained = self._require_resume_receipt_identity(resume_store, request)
                claim = self._latest_resume_claim(resume_store, retained)
                if claim is None:
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="CLAIM_NOT_FOUND"
                    )
                if (
                    retained.receipt.delivery_state != "QUEUED"
                    or claim.latest_event_kind != "ADMITTED"
                ):
                    if claim.latest_event_kind == "NO_DISPATCH":
                        return ProductTaskResumeReconciliationResult(
                            status="NO_DISPATCH", claim=claim
                        )
                    if claim.latest_event_kind == "DELIVERED":
                        return ProductTaskResumeReconciliationResult(
                            status="DELIVERED", claim=claim
                        )
                    if claim.latest_event_kind == "UNRESOLVED":
                        return ProductTaskResumeReconciliationResult(
                            status="UNRESOLVED", claim=claim
                        )
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="REQUEST_NOT_QUEUED"
                    )
                current_terminal_claim = (
                    _allow_current_terminal_claim and claim.generation == owner_generation
                )
                if (
                    claim.runtime_id != runtime_id
                    or (claim.generation >= owner_generation and not current_terminal_claim)
                    or claim.project_id != key.project_id
                    or claim.task_id != key.task_id
                    or claim.client_request_id != body.client_request_id
                    or claim.events[-1].event_kind != "ADMITTED"
                    or claim.events[-1].claim_id != claim.claim_id
                ):
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="CLAIM_NOT_ABANDONED", claim=claim
                    )
                if current_terminal_claim and not await self._has_terminal_task_closure(key):
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="CLAIM_NOT_ABANDONED", claim=claim
                    )
                self._require_resume_lease(lease, generation, owner_generation)
                if self._workspaces.has_product_identity_bindings:
                    await self._call(self._workspaces.validate_binding, key.task_id)

                try:
                    recovery = await self._recover_only_locked(key, lease)
                except (
                    RunnerBlocked,
                    RunnerConflict,
                    RunnerRefused,
                    StorageError,
                    ValidationError,
                    WorkspaceError,
                ):
                    evidence = _ResumeClaimEvidence(
                        event_kind="UNRESOLVED",
                        outcome="JOURNAL_UNAVAILABLE",
                        payload={"recovery": "UNAVAILABLE", "claim_id": claim.claim_id},
                    )
                else:
                    if recovery.status == "RECOVERING":
                        current = await self._resume_baseline(key)
                        evidence = _ResumeClaimEvidence(
                            event_kind="UNRESOLVED",
                            outcome=(
                                "DISPATCH_FENCED"
                                if recovery.process_boundary == "UNPROVEN"
                                else "DISPATCH_AMBIGUOUS"
                            ),
                            payload={
                                "recovery": recovery.status,
                                "baseline": claim.baseline.model_dump(mode="json", warnings=False),
                                "current": current.model_dump(mode="json", warnings=False),
                            },
                            task_revision=current.task_revision,
                            run_scope=current.run_scope,
                            run_revision=current.run_revision,
                        )
                    else:
                        try:
                            evidence = await self._classify_resume_claim(key, claim, recovery)
                        except _ResumeClaimEvidenceFailure as error:
                            current = await self._resume_baseline(key)
                            evidence = _ResumeClaimEvidence(
                                event_kind="UNRESOLVED",
                                outcome=error.outcome,
                                payload={
                                    "claim_id": claim.claim_id,
                                    "outcome": error.outcome,
                                    "current": current.model_dump(mode="json", warnings=False),
                                },
                                task_revision=current.task_revision,
                                run_scope=current.run_scope,
                                run_revision=current.run_revision,
                            )
                        except (
                            RunnerBlocked,
                            RunnerConflict,
                            RunnerRefused,
                            StorageError,
                            ValidationError,
                            WorkspaceError,
                        ):
                            evidence = _ResumeClaimEvidence(
                                event_kind="UNRESOLVED",
                                outcome="JOURNAL_UNAVAILABLE",
                                payload={
                                    "claim_id": claim.claim_id,
                                    "outcome": "JOURNAL_UNAVAILABLE",
                                },
                            )

                if current_terminal_claim and evidence.event_kind == "NO_DISPATCH":
                    head = await self._head(key)
                    current = await self._resume_baseline(key)
                    if not await self._has_terminal_task_closure(key):
                        return ProductTaskResumeReconciliationResult(
                            status="DEFERRED", reason="CLAIM_NOT_ABANDONED", claim=claim
                        )
                    evidence = _ResumeClaimEvidence(
                        event_kind="DELIVERED",
                        outcome="NO_OP",
                        payload={
                            "kind": "TASK_TERMINAL_BEFORE_RESUME_DISPATCH",
                            "task_revision": current.task_revision,
                            "task_state": head.task.state,
                            "closure": (
                                None
                                if head.closure is None
                                else head.closure.model_dump(mode="json", warnings=False)
                            ),
                            "run_scope": (
                                None
                                if current.run_scope is None
                                else current.run_scope.model_dump(mode="json", warnings=False)
                            ),
                            "run_revision": current.run_revision,
                            "pre_cancellation_evidence": evidence.payload,
                        },
                        task_revision=current.task_revision,
                        run_scope=current.run_scope,
                        run_revision=current.run_revision,
                    )
                if evidence.event_kind == "NO_DISPATCH" and evidence.run_scope is None:
                    evidence = _ResumeClaimEvidence(
                        event_kind="UNRESOLVED",
                        outcome="TASK_SCOPE_MISMATCH",
                        payload={"claim_id": claim.claim_id, "outcome": "TASK_SCOPE_MISMATCH"},
                        task_revision=evidence.task_revision,
                    )
                evidence_sha256 = self._resume_evidence_digest(
                    {
                        "claim_id": claim.claim_id,
                        "baseline": claim.baseline.model_dump(mode="json", warnings=False),
                        "event_kind": evidence.event_kind,
                        "outcome": evidence.outcome,
                        "evidence": evidence.payload,
                    }
                )
                event = ProductTaskResumeClaimEventDraft(
                    event_id=self._digest_id(
                        "re",
                        {
                            "claim_id": claim.claim_id,
                            "kind": evidence.event_kind,
                            "outcome": evidence.outcome,
                            "evidence_sha256": evidence_sha256,
                        },
                    ),
                    event_kind=evidence.event_kind,
                    recorded_at=max(self._now(), claim.events[-1].recorded_at),
                    outcome=evidence.outcome,
                    task_revision=evidence.task_revision,
                    run_scope=evidence.run_scope,
                    run_revision=evidence.run_revision,
                    evidence_sha256=evidence_sha256,
                )
                try:
                    self._require_resume_lease(lease, generation, owner_generation)
                    async with lease.admission(generation):
                        recorded = resume_store.record_claim_event(
                            key.project_id,
                            key.task_id,
                            body.client_request_id,
                            claim.claim_id,
                            event,
                        )
                except ProductProcessUseGateError:
                    return ProductTaskResumeReconciliationResult(
                        status="DEFERRED", reason="PROCESS_USE_CLOSED", claim=claim
                    )
                return ProductTaskResumeReconciliationResult(
                    status=evidence.event_kind, claim=recorded
                )

            async def closed() -> ProductTaskResumeReconciliationResult:
                return ProductTaskResumeReconciliationResult(
                    status="DEFERRED", reason="PROCESS_USE_CLOSED"
                )

            return await self._with_process_use(key, task_lock, visit, closed)

    async def complete_drained_resume_claim(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> ProductTaskResumeReconciliationResult:
        """Settle a drained same-generation resume claim only after exact terminal closure."""
        return await self.reconcile_resume_claim(
            request,
            key,
            resume_store,
            runtime_id=runtime_id,
            owner_generation=owner_generation,
            _allow_current_terminal_claim=True,
        )

    async def _has_terminal_task_closure(self, key: TaskKey) -> bool:
        head = await self._head(key)
        if head.task.state not in _TERMINAL or head.closure is None or head.current_run is None:
            return False
        stored = await self._bundle(head.current_run)
        return (
            head.closure.run_state == stored.bundle.run.state
            and head.closure.run_storage_revision == stored.storage_revision
            and stored.bundle.run.state in _TERMINAL
            and stored.bundle.run.finished_at is not None
        )

    def _require_resume_receipt_identity(
        self,
        store: ProductTaskResumeStore,
        request: StoredProductTaskResumeRequest,
    ) -> StoredProductTaskResumeRequest:
        body = request.request
        current = store.get_by_identity(body.project_id, body.task_id, body.client_request_id)
        if current is None or current.request != body:
            raise RunnerConflict("stored resume request changed or is unavailable")
        retained = current.receipt
        observed = request.receipt
        if (
            retained.project_id != observed.project_id
            or retained.task_id != observed.task_id
            or retained.client_request_id != observed.client_request_id
            or retained.sequence != observed.sequence
            or retained.request_sha256 != observed.request_sha256
            or retained.recorded_at != observed.recorded_at
        ):
            raise RunnerConflict("stored resume receipt identity changed")
        return current

    async def _classify_resume_claim(
        self,
        key: TaskKey,
        claim: ProductTaskResumeClaim,
        recovery: RecoveryOutcome,
    ) -> _ResumeClaimEvidence:
        """Compare retained claim baseline with exact historical and current Task/Run facts."""
        if recovery.status != "READY":
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        baseline = claim.baseline
        task_history = await self._call(self._tasks.get_task_revision, key, baseline.task_revision)
        if type(task_history) is not TaskWriteReceipt:
            raise _ResumeClaimEvidenceFailure("JOURNAL_UNAVAILABLE")
        historical_task = task_history.stored
        if (
            historical_task.storage_revision != baseline.task_revision
            or historical_task.key != key
            or historical_task.task.runner_kind != "PRODUCT"
            or historical_task.current_run != baseline.run_scope
        ):
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        current_head = await self._head(key)
        if immutable_task_inputs(current_head.task) != immutable_task_inputs(historical_task.task):
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        if current_head.current_run != baseline.run_scope:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")

        if baseline.run_scope is None or baseline.run_revision is None:
            if historical_task.current_run is not None or current_head.current_run is not None:
                raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
            if current_head.storage_revision != baseline.task_revision:
                raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
            if current_head.task.state in {*_TERMINAL, "WAITING_FOR_APPROVAL"}:
                return _ResumeClaimEvidence(
                    event_kind="DELIVERED",
                    outcome="NO_OP",
                    payload={
                        "task_revision": current_head.storage_revision,
                        "task_state": current_head.task.state,
                        "baseline_run": None,
                    },
                    task_revision=current_head.storage_revision,
                )
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")

        run_revision_reader = getattr(self._execution, "get_run_revision", None)
        if not callable(run_revision_reader):
            raise _ResumeClaimEvidenceFailure("JOURNAL_UNAVAILABLE")
        run_history = cast(ExecutionRunHistory, self._execution)
        historical_run = await self._call(
            run_history.get_run_revision, baseline.run_scope, baseline.run_revision
        )
        if type(historical_run) is not ExecutionWriteReceipt:
            raise _ResumeClaimEvidenceFailure("JOURNAL_UNAVAILABLE")
        history_bundle = historical_run.stored
        history_scope = baseline.run_scope
        if (
            history_bundle.storage_revision != baseline.run_revision
            or history_bundle.scope != history_scope
            or history_bundle.bundle.run.scope != history_scope
            or history_bundle.bundle.task.project_id != key.project_id
            or history_bundle.bundle.task.task_id != key.task_id
            or history_bundle.bundle.task.runner_kind != "PRODUCT"
            or history_bundle.bundle.snapshot.snapshot_id != historical_task.task.snapshot_id
            or history_bundle.bundle.run.snapshot_id != historical_task.task.snapshot_id
            or immutable_task_inputs(history_bundle.bundle.task)
            != immutable_task_inputs(historical_task.task)
        ):
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")

        current = await self._resume_baseline(key)
        if current.run_scope != history_scope or current.run_revision is None:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        current_stored = await self._bundle(history_scope)
        current_bundle = current_stored.bundle
        task_run_state_matches = current_bundle.run.state == current_head.task.state
        durable_review_wait_divergence = (
            current_head.task.state == "WAITING_FOR_APPROVAL"
            and current_bundle.run.state == "RUNNING"
        )
        if not task_run_state_matches and not durable_review_wait_divergence:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        historical_attempts = history_bundle.bundle.attempts
        current_attempts = current_bundle.attempts
        baseline_ids = tuple(item.attempt_id for item in baseline.attempts)
        if tuple(item.attempt_id for item in historical_attempts) != baseline_ids:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        if tuple(item.attempt_id for item in current_attempts[: len(baseline_ids)]) != baseline_ids:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        if current_stored.scope != history_scope or current_bundle.run.scope != history_scope:
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")

        baseline_by_id = {item.attempt_id: item for item in baseline.attempts}
        history_by_id = {item.attempt_id: item for item in historical_attempts}
        observed_kinds: list[str] = []
        for attempt in current_attempts:
            if attempt.scope != history_scope:
                raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
            key_for_attempt = self._resume_invocation_key(history_scope, current_bundle, attempt)
            if attempt.attempt_id in baseline_by_id:
                baseline_item = baseline_by_id[attempt.attempt_id]
                if baseline_item.invocation_key != key_for_attempt:
                    raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
                historical_attempt = history_by_id[attempt.attempt_id]
                if historical_attempt.scope != history_scope:
                    raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
            invocation = await self._invocation(history_scope, attempt.attempt_id)
            if invocation is not None and invocation.key != key_for_attempt:
                raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
            if attempt.attempt_id in baseline_by_id:
                prior = baseline_by_id[attempt.attempt_id]
                if prior.invocation_observation == "PRESENT":
                    if (
                        invocation is None
                        or self._resume_evidence_digest(
                            invocation.model_dump(mode="json", warnings=False)
                        )
                        != prior.invocation_sha256
                        or attempt != history_by_id[attempt.attempt_id]
                    ):
                        raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
                elif invocation is None:
                    pass
            evidence_kind = await self._resume_attempt_delivery_kind(
                history_scope, current_bundle, attempt, invocation
            )
            observed_kinds.append(evidence_kind)

        new_attempts = current_attempts[len(baseline_ids) :]
        new_kinds = observed_kinds[len(baseline_ids) :]
        if any(kind == "SETTLED" for kind in new_kinds):
            return _ResumeClaimEvidence(
                event_kind="DELIVERED",
                outcome="FORWARD_VISIT",
                payload={
                    "task_revision": current.task_revision,
                    "task_state": current_head.task.state,
                    "run_scope": history_scope.model_dump(mode="json", warnings=False),
                    "run_revision": current.run_revision,
                    "new_attempt_ids": tuple(item.attempt_id for item in new_attempts),
                    "attempt_kinds": tuple(new_kinds),
                },
                task_revision=current.task_revision,
                run_scope=history_scope,
                run_revision=current.run_revision,
            )

        if any(
            kind not in {"ABSENT", "PLANNED", "NOT_STARTED", "SETTLED"} for kind in observed_kinds
        ):
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        for attempt in current_attempts:
            old_actions = tuple(
                item
                for item in history_bundle.bundle.actions
                if item.intent.attempt_id == attempt.attempt_id
            )
            new_actions = tuple(
                item
                for item in current_bundle.actions
                if item.intent.attempt_id == attempt.attempt_id
            )
            if attempt.attempt_id in baseline_by_id and old_actions != new_actions:
                if observed_kinds[current_attempts.index(attempt)] != "NOT_STARTED":
                    raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
            if (
                observed_kinds[current_attempts.index(attempt)]
                in {"ABSENT", "PLANNED", "NOT_STARTED"}
                and new_actions
            ):
                raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")

        unchanged = (
            current.task_revision == baseline.task_revision
            and current.run_revision == baseline.run_revision
            and not new_attempts
            and all(
                kind in {"ABSENT", "PLANNED", "NOT_STARTED", "SETTLED"} for kind in observed_kinds
            )
        )
        no_dispatch = all(kind != "SETTLED" for kind in new_kinds)
        if unchanged and current_head.task.state in {*_TERMINAL, "WAITING_FOR_APPROVAL"}:
            return _ResumeClaimEvidence(
                event_kind="DELIVERED",
                outcome="NO_OP",
                payload={
                    "task_revision": current.task_revision,
                    "task_state": current_head.task.state,
                    "run_scope": history_scope.model_dump(mode="json", warnings=False),
                    "run_revision": current.run_revision,
                    "baseline_unchanged": True,
                },
                task_revision=current.task_revision,
                run_scope=history_scope,
                run_revision=current.run_revision,
            )
        if no_dispatch:
            if not observed_kinds or any(kind == "ABSENT" for kind in observed_kinds):
                outcome: Literal[
                    "PRE_DISPATCH_ABSENT", "PRE_DISPATCH_PLANNED", "VERIFIED_NOT_STARTED"
                ] = "PRE_DISPATCH_ABSENT"
            elif any(kind == "PLANNED" for kind in observed_kinds):
                outcome = "PRE_DISPATCH_PLANNED"
            else:
                outcome = "VERIFIED_NOT_STARTED"
            return _ResumeClaimEvidence(
                event_kind="NO_DISPATCH",
                outcome=outcome,
                payload={
                    "task_revision": current.task_revision,
                    "run_scope": history_scope.model_dump(mode="json", warnings=False),
                    "run_revision": current.run_revision,
                    "baseline_run_revision": baseline.run_revision,
                    "attempt_ids": tuple(item.attempt_id for item in current_attempts),
                    "attempt_kinds": tuple(observed_kinds),
                },
                task_revision=current.task_revision,
                run_scope=history_scope,
                run_revision=current.run_revision,
            )
        raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")

    @staticmethod
    def _resume_invocation_key(
        scope: RunScope, bundle: ExecutionBundle, attempt: AttemptRecord
    ) -> ProviderInvocationKey:
        step_ordinal = next(
            (
                index
                for index, item in enumerate(bundle.steps, 1)
                if item.step_id == attempt.step_id
            ),
            None,
        )
        if step_ordinal is None:
            raise RunnerConflict("resume Attempt has no exact Step lineage")
        return ProviderInvocationKey(
            scope=scope,
            attempt_id=attempt.attempt_id,
            request_id=f"request.{step_ordinal}.{attempt.attempt_number}",
        )

    async def _resume_attempt_delivery_kind(
        self,
        scope: RunScope,
        bundle: ExecutionBundle,
        attempt: AttemptRecord,
        invocation: ProviderInvocationRecord | None,
    ) -> str:
        if attempt.reconciliation is not None:
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        actions = tuple(
            item for item in bundle.actions if item.intent.attempt_id == attempt.attempt_id
        )
        if invocation is None:
            entries = await self._call(
                self._invocations.get_live_actions_for_attempt, scope, attempt.attempt_id
            )
            if entries or actions or attempt.outcome != "PENDING" or attempt.started_at is not None:
                raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
            return "ABSENT"
        request = invocation.plan.request
        if (
            request.scope != scope
            or request.attempt_id != attempt.attempt_id
            or request.step_id != attempt.step_id
            or request.agent_id != attempt.agent_id
            or request.profile_id != attempt.profile_id
            or request.provider.provider_id != attempt.provider_id
            or request.snapshot_id != bundle.snapshot.snapshot_id
        ):
            raise _ResumeClaimEvidenceFailure("TASK_SCOPE_MISMATCH")
        entries = await self._live_entries(scope, attempt.attempt_id, invocation)
        self._require_journal_rows(bundle, attempt.attempt_id, invocation.plan, entries)
        if invocation.phase == "PLANNED":
            if (
                invocation.receipt is not None
                or entries
                or actions
                or attempt.outcome != "PENDING"
                or attempt.started_at is not None
            ):
                raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
            return "PLANNED"
        if invocation.phase == "DISPATCHED":
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        if not receipt_is_settled(invocation):
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        result = (
            invocation.receipt.response.exchange.result if invocation.receipt is not None else None
        )
        if (
            result is None
            or attempt.outcome != result.outcome
            or attempt.started_at != result.started_at
            or attempt.finished_at != result.finished_at
        ):
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        if self._is_runner_not_started(invocation):
            if attempt.outcome != "FAILED" or attempt.started_at is not None or actions or entries:
                raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
            return "NOT_STARTED"
        if any(item.outcome not in {"SUCCEEDED", "FAILED", "CANCELLED"} for item in actions):
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        try:
            unknown = unknown_outcome_action_ids(invocation, entries)
        except ValueError as error:
            raise _ResumeClaimEvidenceFailure("JOURNAL_UNAVAILABLE") from error
        if unknown:
            raise _ResumeClaimEvidenceFailure("DISPATCH_AMBIGUOUS")
        return "SETTLED"

    @staticmethod
    def _is_runner_not_started(invocation: ProviderInvocationRecord) -> bool:
        if not is_not_started(invocation) or invocation.receipt is None:
            return False
        result = invocation.receipt.response.exchange.result
        return bool(
            invocation.phase == "RECEIVED"
            and result is not None
            and result.outcome == "FAILED"
            and result.started_at is None
            and result.effects == "NONE"
            and result.process_terminated is True
            and result.request_id == invocation.key.request_id
            and result.scope == invocation.key.scope
            and result.attempt_id == invocation.key.attempt_id
            and not invocation.receipt.response.actions
        )

    def _validate_resume_identity(
        self, request: StoredProductTaskResumeRequest, key: TaskKey
    ) -> None:
        body = request.request
        if (
            type(body) is not ProductTaskResumeRequest
            or body.project_id != key.project_id
            or body.task_id != key.task_id
            or key.project_id != self._project_id
            or request.receipt.delivery_state != "QUEUED"
        ):
            raise RunnerRefused("resume request is outside this queued PRODUCT Task scope")

    @staticmethod
    def _require_resume_lease(
        lease: _ProcessUseLease, generation: str, owner_generation: int
    ) -> None:
        if generation != str(owner_generation) or lease.generation != generation:
            raise RunnerRefused("resume owner generation no longer matches its process-use lease")

    def _require_queued_resume(
        self,
        store: ProductTaskResumeStore,
        request: StoredProductTaskResumeRequest,
    ) -> StoredProductTaskResumeRequest | None:
        body = request.request
        current = store.get_by_identity(body.project_id, body.task_id, body.client_request_id)
        if current is None or current.request != body:
            raise RunnerConflict("stored resume request changed or is unavailable")
        retained = current.receipt
        observed = request.receipt
        if (
            retained.project_id != observed.project_id
            or retained.task_id != observed.task_id
            or retained.client_request_id != observed.client_request_id
            or retained.sequence != observed.sequence
            or retained.request_sha256 != observed.request_sha256
            or retained.recorded_at != observed.recorded_at
        ):
            raise RunnerConflict("stored resume receipt identity changed")
        if current.receipt.delivery_state != "QUEUED":
            return None
        return current

    @staticmethod
    def _latest_resume_claim(
        store: ProductTaskResumeStore,
        request: StoredProductTaskResumeRequest,
    ) -> ProductTaskResumeClaim | None:
        body = request.request
        receipt = request.receipt
        if receipt.latest_claim_id is None:
            if receipt.latest_claim_event_kind is not None:
                raise RunnerConflict("resume request has a claim event without a claim identity")
            return None
        claim = store.get_claim(
            body.project_id,
            body.task_id,
            body.client_request_id,
            receipt.latest_claim_id,
        )
        if (
            claim is None
            or claim.claim_id != receipt.latest_claim_id
            or claim.latest_event_kind != receipt.latest_claim_event_kind
            or claim.project_id != body.project_id
            or claim.task_id != body.task_id
            or claim.client_request_id != body.client_request_id
        ):
            raise RunnerConflict("resume request claim projection does not match its exact claim")
        return claim

    async def _resume_baseline(
        self, key: TaskKey, *, expected_task_state: TaskState | None = None
    ) -> ProductTaskResumeBaseline:
        head = await self._head(key)
        if expected_task_state is not None and head.task.state != expected_task_state:
            raise RunnerConflict("resume Task state changed outside the observed owner visit")
        scope = head.current_run
        if scope is None:
            return ProductTaskResumeBaseline(task_revision=head.storage_revision)
        if scope.project_id != key.project_id or scope.task_id != key.task_id:
            raise RunnerConflict("resume Task Run scope does not match the exact Task")
        stored = await self._bundle(scope)
        if (
            stored.scope != scope
            or stored.bundle.run.scope != scope
            or stored.bundle.task.project_id != key.project_id
            or stored.bundle.task.task_id != key.task_id
            or stored.bundle.task.runner_kind != "PRODUCT"
            or stored.bundle.snapshot.snapshot_id != head.task.snapshot_id
            or stored.bundle.run.snapshot_id != head.task.snapshot_id
            or immutable_task_inputs(stored.bundle.task) != immutable_task_inputs(head.task)
        ):
            raise RunnerConflict("resume Task and Run evidence disagree")
        baselines: list[ProductTaskResumeAttemptBaseline] = []
        for attempt in stored.bundle.attempts:
            step_ordinal = next(
                (
                    index
                    for index, item in enumerate(stored.bundle.steps, 1)
                    if item.step_id == attempt.step_id
                ),
                None,
            )
            if step_ordinal is None:
                raise RunnerConflict("resume Attempt has no exact Step lineage")
            invocation_key = ProviderInvocationKey(
                scope=scope,
                attempt_id=attempt.attempt_id,
                request_id=f"request.{step_ordinal}.{attempt.attempt_number}",
            )
            invocation = await self._invocation(scope, attempt.attempt_id)
            if invocation is None:
                observation: Literal["ABSENT", "PRESENT"] = "ABSENT"
                digest = None
            else:
                if invocation.key != invocation_key:
                    raise RunnerConflict("resume invocation identity does not match its Attempt")
                observation = "PRESENT"
                digest = self._resume_evidence_digest(
                    invocation.model_dump(mode="json", warnings=False)
                )
            baselines.append(
                ProductTaskResumeAttemptBaseline(
                    attempt_id=attempt.attempt_id,
                    invocation_key=invocation_key,
                    invocation_observation=observation,
                    invocation_sha256=digest,
                )
            )
        return ProductTaskResumeBaseline(
            task_revision=head.storage_revision,
            run_scope=scope,
            run_revision=stored.storage_revision,
            attempts=tuple(baselines),
        )

    @staticmethod
    def _resume_evidence_digest(value: object) -> str:
        encoded = json.dumps(
            value,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return hashlib.sha256(encoded).hexdigest()

    async def record_review(
        self,
        key: TaskKey,
        *,
        decision: Literal["APPROVED", "REJECTED"],
        actor_id: str,
        expected_result_artifact_id: str | None = None,
        expected_result_artifact_sha256: str | None = None,
    ) -> RunnerOutcome:
        """Store the user's review, publish its report, end the Run and close the Task.

        The branch head is read from the workspace here and nowhere else (a later commit
        invalidates a pending review). Repeating the call after a failure finishes the rest.
        """
        with self._lock(key):
            head = await self._head(key)
            has_expected_artifact = expected_result_artifact_id is not None
            has_expected_digest = expected_result_artifact_sha256 is not None
            if has_expected_artifact != has_expected_digest:
                raise RunnerRefused("the expected review result is incomplete")
            if head.review is None:
                if head.task.state != "WAITING_FOR_APPROVAL" or not head.task.result_artifact_refs:
                    raise RunnerRefused("the Task is not waiting for a review decision")
                result_artifact = head.task.result_artifact_refs[-1]
                if has_expected_artifact:
                    if result_artifact.artifact_id != expected_result_artifact_id:
                        raise RunnerConflict("the reviewed result changed")
                    result_record = await self._call(self._execution.get_artifact, result_artifact)
                    if (
                        not isinstance(result_record, ArtifactRecord)
                        or result_record.artifact_id != result_artifact.artifact_id
                        or result_record.scope != result_artifact.scope
                        or result_record.content_sha256 != expected_result_artifact_sha256
                    ):
                        raise RunnerConflict("the reviewed result digest changed")
                inspection = await self._call(self._workspaces.inspect, key.task_id)
                await self._call(
                    functools.partial(
                        record_user_review,
                        key,
                        decision=decision,
                        actor_id=actor_id,
                        decided_at=self._now(),
                        result_artifact=result_artifact,
                        current_head_commit_id=inspection.head_commit,
                        task_store=self._tasks,
                        execution_store=self._execution,
                        content_store=self._content,
                    )
                )
            else:
                if head.review.decision != decision:
                    raise RunnerRefused("a different review decision is already stored")
                if has_expected_artifact and (
                    head.review.result_artifact.artifact_id != expected_result_artifact_id
                    or head.review.result_artifact_sha256 != expected_result_artifact_sha256
                ):
                    raise RunnerConflict("a different review result is already stored")
            return await self._finish_review(key)

    async def reconcile_attempt(
        self,
        key: TaskKey,
        attempt_id: str,
        *,
        actor_kind: Literal["RUNNER", "USER"],
        actor_id: str,
        reason: str,
        confining_rules: Sequence[ConfiningRule] = (),
    ) -> ProductProjection:
        """Record the decision that resolves an UNKNOWN Attempt (it stays RECOVERING).

        The workspace is checkpointed first and its head is pinned in the record. Confining
        rule ids must be declared (as permission ids) by the Attempt's Agent or Role in the
        Run's pinned snapshot; until Developer rules exist (M2-02) callers pass none, so every
        unknown-outcome ALLOW needs a user decision. Resuming the Task is not done here.
        When a process-boundary port is configured, it must prove the Attempt's profile empty
        before this public decision path checkpoints or mutates the Run. Without a port the
        caller is responsible for ensuring the provider process has already stopped.
        """
        with self._lock(key) as task_lock:

            async def reconcile(lease: _ProcessUseLease | None) -> ProductProjection:
                task_lock.revalidate(key)
                return await self._reconcile_attempt_locked(
                    key,
                    attempt_id,
                    actor_kind=actor_kind,
                    actor_id=actor_id,
                    reason=reason,
                    confining_rules=confining_rules,
                    lease=lease,
                )

            async def closed() -> ProductProjection:
                raise RunnerBlocked("generation process-use admission is closed")

            return await self._with_process_use(key, task_lock, reconcile, closed)

    async def _reconcile_attempt_locked(
        self,
        key: TaskKey,
        attempt_id: str,
        *,
        actor_kind: Literal["RUNNER", "USER"],
        actor_id: str,
        reason: str,
        confining_rules: Sequence[ConfiningRule],
        lease: _ProcessUseLease | None,
    ) -> ProductProjection:
        """Reconcile while the exact Task lock and optional generation lease remain held."""
        if self._boundary_proof_consumer_v2 is not None and lease is None:
            raise RunnerBlocked("typed proof consumption requires an admitted generation lease")
        typed_proof: ProcessBoundaryProofV2 | None = None
        if self._boundary_v2 is not None:
            head = await self._head(key)
            if head.current_run is None:
                raise RunnerRefused("the Task has no Run")
            stored = await self._bundle(head.current_run)
            attempt = next(
                (item for item in stored.bundle.attempts if item.attempt_id == attempt_id),
                None,
            )
            if attempt is None:
                raise RunnerRefused("the Run has no such Attempt")
            invocation = await self._invocation(head.current_run, attempt_id)
            typed_proof = await self._prove_boundary_v2(head.current_run, attempt, invocation)
            if typed_proof is None or typed_proof.empty is not True:
                raise RunnerBlocked("the Attempt process boundary is not proven empty")

        if self._boundary_v2 is not None and lease is not None:
            assert self._process_use_generation is not None
            try:
                async with lease.admission(self._process_use_generation):
                    return await self._run_deferred_cancellation_phase(
                        self._reconcile_attempt_proven_locked(
                            key,
                            attempt_id,
                            actor_kind=actor_kind,
                            actor_id=actor_id,
                            reason=reason,
                            confining_rules=confining_rules,
                            typed_proof=typed_proof,
                        )
                    )
            except ProductProcessUseGateError as error:
                raise RunnerBlocked(
                    "generation process-use admission closed before proof consumption"
                ) from error
        if self._boundary_proof_consumer_v2 is not None:
            raise RunnerBlocked("typed proof consumption requires an admitted generation lease")
        return await self._reconcile_attempt_proven_locked(
            key,
            attempt_id,
            actor_kind=actor_kind,
            actor_id=actor_id,
            reason=reason,
            confining_rules=confining_rules,
            typed_proof=typed_proof,
        )

    async def _reconcile_attempt_proven_locked(
        self,
        key: TaskKey,
        attempt_id: str,
        *,
        actor_kind: Literal["RUNNER", "USER"],
        actor_id: str,
        reason: str,
        confining_rules: Sequence[ConfiningRule],
        typed_proof: ProcessBoundaryProofV2 | None = None,
    ) -> ProductProjection:
        if self._boundary_v2 is not None:
            if not await self._validate_fresh_typed_proof(key, attempt_id, typed_proof):
                raise RunnerBlocked("the Attempt process boundary is not proven empty")
        elif self._boundary is not None:
            head = await self._head(key)
            if head.current_run is None:
                raise RunnerRefused("the Task has no Run")
            stored = await self._bundle(head.current_run)
            attempt = next(
                (item for item in stored.bundle.attempts if item.attempt_id == attempt_id),
                None,
            )
            if attempt is None:
                raise RunnerRefused("the Run has no such Attempt")
            proof = await self._prove_boundary(attempt.profile_id)
            if proof is None or not proof.empty:
                raise RunnerBlocked("the profile process boundary is not proven empty")
        return await self._reconcile_locked(
            key,
            attempt_id,
            actor_kind=actor_kind,
            actor_id=actor_id,
            reason=reason,
            confining_rules=tuple(confining_rules),
        )

    async def due_quota_waits(
        self,
        now: datetime,
        *,
        after: TaskPageCursor | None = None,
        page_size: int = 128,
    ) -> QuotaWaitPage:
        """Reconcile exactly one bounded TaskStore page without provider activity."""
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise RunnerRefused("now must be an aware datetime")
        if type(page_size) is not int or not 1 <= page_size <= 128:
            raise RunnerRefused("page_size must be an integer from 1 through 128")
        if after is not None:
            if not isinstance(after, TaskPageCursor):
                raise RunnerRefused("after must be a TaskPageCursor or None")
            try:
                after = TaskPageCursor.model_validate_json(after.model_dump_json())
            except (ValidationError, ValueError, TypeError) as error:
                raise RunnerRefused("Task page cursor is invalid") from error
            if after.project_id != self._project_id:
                raise RunnerRefused("Task page cursor belongs to another Project")

        list_page = getattr(self._tasks, "list_project_task_heads", None)
        page_type: type[TaskHeadPage] | type[TaskPage]
        if callable(list_page):
            page_type = TaskHeadPage
        else:
            list_page = self._tasks.list_project_tasks
            page_type = TaskPage
        page: TaskHeadPage | TaskPage = await self._call(
            list_page,
            self._project_id,
            after=after,
            page_size=page_size,
        )
        if not isinstance(page, page_type):
            raise RunnerBlocked("TaskStore returned an invalid Task page")
        due: list[TaskKey] = []
        for item in page.items:
            key = item.key
            if key.project_id != self._project_id:
                raise RunnerBlocked("TaskStore returned a Task from another Project")
            task = item if isinstance(item, TaskHeadSummary) else item.task
            if task.runner_kind != "PRODUCT" or task.state != "WAITING_FOR_QUOTA":
                continue
            wait = await self._call(self._waits.get, key.project_id, key.task_id)
            retry = await self._observation_retry(key)
            if retry is not None:
                if now >= retry.next_retry_at:
                    due.append(key)
                continue
            if wait is None or now >= wait.next_check_at:
                due.append(key)
        return QuotaWaitPage(task_keys=tuple(due), next_cursor=page.next_cursor)

    async def visit_due_quota_wait(
        self, key: TaskKey, *, cancellation: asyncio.Event | None = None
    ) -> RunnerOutcome | None:
        """Revalidate a page candidate under its composite Task lock before resuming it.

        Returns None when the Task is no longer waiting or its matching wait hint is still in
        the future. Generic `run` remains an explicit resume and does not apply this filter.
        """
        key = self._validated_key(key)
        if key.project_id != self._project_id:
            raise RunnerRefused("Task belongs to another Project")
        with self._lock(key) as task_lock:

            async def visit(lease: _ProcessUseLease | None) -> RunnerOutcome | None:
                head = await self._call(self._tasks.get_task, key)
                if (
                    head is None
                    or head.task.project_id != key.project_id
                    or head.task.task_id != key.task_id
                    or head.task.runner_kind != "PRODUCT"
                    or head.task.state != "WAITING_FOR_QUOTA"
                ):
                    return None
                now = self._now()
                wait = await self._call(self._waits.get, key.project_id, key.task_id)
                retry = await self._observation_retry(key)
                if retry is not None:
                    if now < retry.next_retry_at:
                        return None
                    return await self._run_locked(key, cancellation, lease)
                if wait is not None and now < wait.next_check_at:
                    return None
                return await self._run_locked(key, cancellation, lease)

            return await self._with_process_use(
                key,
                task_lock,
                visit,
                lambda: self._closed_runner_outcome(key),
            )

    async def _with_process_use(
        self,
        key: TaskKey,
        task_lock: _ProductTaskLockCapability,
        visit: Callable[[_ProcessUseLease | None], Awaitable[T]],
        closed: Callable[[], Awaitable[T]],
    ) -> T:
        gate = self._process_use_gate
        generation = self._process_use_generation
        if gate is None or generation is None:
            return await visit(None)
        task_lock.revalidate(key)
        lease = await gate.acquire_if_open(generation)
        if lease is None:
            return await closed()
        visit_token = _OWNER_VISIT.set(
            _OwnerVisit(key=key, task_lock=task_lock, lease=cast(_ProcessUseLease, lease))
        )
        try:
            task_lock.revalidate(key)
            return await visit(cast(_ProcessUseLease, lease))
        finally:
            try:
                coordinator = self._owner_operation_coordinator
                if coordinator is not None:
                    await coordinator._finish_owner_visit(key, task_lock, cast(Any, lease))
            finally:
                _OWNER_VISIT.reset(visit_token)
                gate.release(lease)

    async def _closed_runner_outcome(self, key: TaskKey) -> RunnerOutcome:
        head = await self._head(key)
        return RunnerOutcome(
            status="DISPATCH_FENCED",
            task_state=head.task.state,
            detail="generation process-use admission is closed",
        )

    async def _closed_recovery_outcome(self, key: TaskKey) -> RecoveryOutcome:
        head = await self._head(key)
        return RecoveryOutcome(
            status="RECOVERING",
            task_state=head.task.state,
            detail="generation process-use admission is closed",
            process_boundary="UNPROVEN",
        )

    async def quota_wait(self, key: TaskKey) -> QuotaWait | None:
        """The recorded wait of a Task (earliest hint, next check, back-off), if any."""
        key = self._validated_key(key)
        return await self._call(self._waits.get, key.project_id, key.task_id)

    async def _reconcile_locked(
        self,
        key: TaskKey,
        attempt_id: str,
        *,
        actor_kind: Literal["RUNNER", "USER"],
        actor_id: str,
        reason: str,
        confining_rules: tuple[ConfiningRule, ...],
    ) -> ProductProjection:
        head = await self._head(key)
        if head.current_run is None:
            raise RunnerRefused("the Task has no Run")
        stored = await self._bundle(head.current_run)
        bundle = stored.bundle
        attempt = next((a for a in bundle.attempts if a.attempt_id == attempt_id), None)
        if attempt is None:
            raise RunnerRefused("the Run has no such Attempt")
        self._require_declared_rules(bundle, attempt, confining_rules)
        if attempt.outcome not in {"UNKNOWN", *_KNOWN_OUTCOMES}:
            await self._project(head.current_run, attempt_id, StepDecision(kind="CONTINUE"))
        commit = await self._checkpoint_head(key.task_id, f"Checkpoint after crash {attempt_id}")
        try:
            record = AttemptReconciliation(
                actor_kind=actor_kind,
                actor_id=actor_id,
                decided_at=max(self._now(), attempt.updated_at),
                reason=reason,
                workspace_commit_id=commit,
                confining_rules=confining_rules,
            )
        except (ValidationError, ValueError) as error:
            raise RunnerRefused("the reconciliation record is not valid") from error
        return await self._call(
            functools.partial(
                reconcile_product_attempt,
                head.current_run,
                attempt_id,
                record,
                StepDecision(kind="CONTINUE"),
                execution_store=self._execution,
                invocation_history=self._invocations,
                task_store=self._tasks,
                live_actions=self._invocations,
            )
        )

    # ---- main loop ----------------------------------------------------------------------

    async def _run_locked(
        self,
        key: TaskKey,
        cancellation: asyncio.Event | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> RunnerOutcome:
        fresh: str | None = None
        for _ in range(_MAX_TRANSITIONS_PER_CALL):
            if cancellation is not None and cancellation.is_set():
                head = await self._head(key)
                return RunnerOutcome(
                    status="DISPATCH_FENCED",
                    task_state=head.task.state,
                    detail="owner generation stopped before another Task transition",
                )
            head = await self._head(key)
            state = head.task.state
            if state in _TERMINAL:
                return RunnerOutcome(status="CLOSED", task_state=state)
            if head.review is not None:
                # The stored decision forbids dispatch: finish it, never add Steps or Attempts.
                return await self._finish_review(key)
            if state == "WAITING_FOR_APPROVAL":
                return RunnerOutcome(status="WAITING_FOR_APPROVAL", task_state=state)
            if head.current_run is None:
                raise RunnerRefused("the Task has not been submitted")
            stored = await self._bundle(head.current_run)
            if state == "RECOVERING":
                open_attempts = [
                    item for item in stored.bundle.attempts if item.outcome not in _KNOWN_OUTCOMES
                ]
                if not open_attempts:
                    # Every interrupted Attempt is resolved (by the runner or by the user): the
                    # Task continues under the normal decision rules.
                    await self._set_task_state(
                        head, "RUNNING", "Interrupted Attempts are resolved; continuing."
                    )
                    continue
                step = await self._resolve_inflight(
                    key, head, stored.bundle, open_attempts[0], process_use_lease
                )
                if step.outcome is not None:
                    return step.outcome
                fresh = step.fresh_failure
                continue
            step = await self._advance(key, head, stored, cancellation, fresh, process_use_lease)
            if step.outcome is not None:
                return step.outcome
            fresh = step.fresh_failure
        raise RunnerConflict("the runner did not settle within its transition bound")

    async def _recover_only_locked(
        self, key: TaskKey, process_use_lease: _ProcessUseLease | None = None
    ) -> RecoveryOutcome:
        """Reconcile existing Attempt records until READY or a recovery boundary is needed."""
        for _ in range(_MAX_TRANSITIONS_PER_CALL):
            head = await self._head(key)
            state = head.task.state
            if state in _TERMINAL or state == "WAITING_FOR_APPROVAL" or head.review is not None:
                return RecoveryOutcome(status="READY", task_state=state)
            if head.current_run is None:
                raise RunnerRefused("the Task has not been submitted")
            stored = await self._bundle(head.current_run)
            open_attempts = [
                item for item in stored.bundle.attempts if item.outcome not in _KNOWN_OUTCOMES
            ]
            if not open_attempts:
                if state == "RECOVERING":
                    await self._set_task_state(
                        head, "RUNNING", "Interrupted Attempts are resolved; continuing."
                    )
                    continue
                return RecoveryOutcome(status="READY", task_state=state)
            interrupted = open_attempts[0]
            invocation = await self._invocation(head.current_run, interrupted.attempt_id)
            if invocation is None:
                # _start_attempt registers before marking or submitting. An absent record proves
                # this Attempt is before the external dispatch boundary; leave it for a distinct
                # run() call to retire through the existing NOT_STARTED journal path.
                return RecoveryOutcome(
                    status="READY",
                    task_state=state,
                    detail="the interrupted Attempt has no invocation and is not dispatched",
                )
            step = await self._resolve_inflight(
                key, head, stored.bundle, interrupted, process_use_lease
            )
            if step.outcome is not None and step.outcome.status == "RECOVERING":
                return RecoveryOutcome(
                    status="RECOVERING",
                    task_state=step.outcome.task_state,
                    detail=step.outcome.detail,
                    process_boundary=step.process_boundary,
                )
        raise RunnerConflict("the recovery pass did not settle within its transition bound")

    async def _advance(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        stored: StoredExecutionBundle,
        cancellation: asyncio.Event | None,
        fresh: str | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        bundle = stored.bundle
        scope = bundle.run.scope
        if bundle.run.state in _TERMINAL:
            if bundle.run.state == "COMPLETED":
                raise RunnerConflict("a COMPLETED Run has no stored review decision")
            return _Next(outcome=await self._close(key, head))
        step = bundle.steps[-1] if bundle.steps else None
        if step is None:
            if (backoff := await self._observation_backoff(head)) is not None:
                return backoff
            return await self._start_first_step(key, head, bundle, cancellation, process_use_lease)
        if step.state == "COMPLETED":
            if self._workflow_enabled(bundle.snapshot):
                # Role boundary: one workflow action per visit; None means visit again.
                return _Next(outcome=await self._workflow_step(key, head, stored))
            return _Next(outcome=await self._publish_result(key, head, bundle))
        if step.state in {"FAILED", "CANCELLED"}:
            return _Next(outcome=await self._end_run_and_close(key, head, bundle))
        attempts = attempts_of(bundle, step.step_id)
        open_attempts = [a for a in attempts if a.outcome not in _KNOWN_OUTCOMES]
        if open_attempts:
            return await self._resolve_inflight(
                key, head, bundle, open_attempts[-1], process_use_lease
            )
        if not attempts:
            if self._workflow_enabled(bundle.snapshot):
                prepared = await self._workflow_prepare_dispatch(key, head, stored)
                if isinstance(prepared, RunnerOutcome):
                    return _Next(outcome=prepared)
                if prepared:
                    return _Next()
            if (backoff := await self._observation_backoff(head)) is not None:
                return backoff
            return await self._start_in_empty_step(
                key, head, bundle, step, cancellation, process_use_lease
            )
        last = attempts[-1]
        if last.outcome in {"SUCCEEDED", "CANCELLED"}:
            await self._project(scope, last.attempt_id, StepDecision(kind="END"))
            return _Next()
        if (backoff := await self._observation_backoff(head)) is not None:
            return backoff
        return await self._plan_after_failure(
            key,
            head,
            bundle,
            step.step_id,
            last,
            fresh == last.attempt_id,
            cancellation,
            process_use_lease,
        )

    # ---- starting work ------------------------------------------------------------------

    async def _start_first_step(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        cancellation: asyncio.Event | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        selection = await self._select(bundle)
        if isinstance(selection, QuotaObservationFailure):
            return _Next(outcome=await self._observation_failed(head))
        if isinstance(selection, NoEligibleAgent):
            return _Next(outcome=await self._wait_for_quota(head, selection.reset_hint))
        return await self._open_step_and_start(
            key, head, bundle, selection, cancellation, process_use_lease
        )

    async def _open_step_and_start(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        selection: Selection,
        cancellation: asyncio.Event | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        adapter = self._build_adapter(key, bundle, selection.agent)
        step_id = f"step.{len(bundle.steps) + 1}"
        target = with_step(
            bundle,
            step_id=step_id,
            agent_id=selection.agent.agent_id,
            description=f"Work on the Task with Agent {selection.agent.agent_id}",
            now=self._now(),
        )
        await self._write_bundle(bundle.run.scope, await self._revision(bundle.run.scope), target)
        return await self._start_attempt(
            key, head, target, step_id, selection, 1, cancellation, adapter, process_use_lease
        )

    async def _start_in_empty_step(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        step: StepRecord,
        cancellation: asyncio.Event | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        """First Attempt of a Step that has none (a SWITCH target or an interrupted first Step).

        The Step's own Agent is preferred. When it is no longer eligible the runner re-chooses
        among the other eligible Agents (or waits when there are none): the Step with no Attempt
        is retired FAILED (reason QUOTA, or LIMIT_REACHED at the Step limit) in the same write
        that opens the replacement, because an Attempt must belong to its Step's Agent.
        """
        assert step.agent_id is not None
        current = next(a for a in bundle.snapshot.agents if a.agent_id == step.agent_id)
        step_role = (current.role_id, current.role_revision)
        attempted_profiles: set[str] = set()
        seen_accounts: set[str] = set()
        quota_until = await self._quota_exclusions(bundle)
        preferred = await self._select(
            bundle,
            exclude_profile_ids=tuple(quota_until),
            only_agent_id=step.agent_id,
            attempted_profiles=attempted_profiles,
            seen_accounts=seen_accounts,
            role=step_role,
        )
        if isinstance(preferred, Selection):
            adapter = self._build_adapter(key, bundle, preferred.agent)
            return await self._start_attempt(
                key,
                head,
                bundle,
                step.step_id,
                preferred,
                1,
                cancellation,
                adapter,
                process_use_lease,
            )
        hints = (
            [preferred.reset_hint]
            if isinstance(preferred, NoEligibleAgent) and preferred.reset_hint is not None
            else []
        )
        hints.extend(quota_until.values())
        other = await self._select(
            bundle,
            exclude_profile_ids=(current.profile_id, *quota_until),
            hints=tuple(hints),
            attempted_profiles=attempted_profiles,
            seen_accounts=seen_accounts,
            role=step_role,
        )
        if isinstance(other, QuotaObservationFailure) or (
            isinstance(preferred, QuotaObservationFailure) and isinstance(other, NoEligibleAgent)
        ):
            return _Next(outcome=await self._observation_failed(head))
        if isinstance(other, NoEligibleAgent):
            return _Next(outcome=await self._wait_for_quota(head, other.reset_hint))
        scope = bundle.run.scope
        limits = await self._effective_run_limits(bundle)
        if len(bundle.steps) >= limits.max_steps_per_run:
            target = with_retired_empty_step(
                bundle, step_id=step.step_id, end_reason="LIMIT_REACHED", now=self._now()
            )
            await self._write_bundle(scope, await self._revision(scope), target)
            return _Next()
        step_id = f"step.{len(bundle.steps) + 1}"
        adapter = self._build_adapter(key, bundle, other.agent)
        target = with_retired_empty_step(
            bundle,
            step_id=step.step_id,
            end_reason="QUOTA",
            now=self._now(),
            next_step_id=step_id,
            next_agent_id=other.agent.agent_id,
            next_description=f"Work on the Task with Agent {other.agent.agent_id}",
        )
        await self._write_bundle(scope, await self._revision(scope), target)
        return await self._start_attempt(
            key, head, target, step_id, other, 1, cancellation, adapter, process_use_lease
        )

    async def _plan_after_failure(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        step_id: str,
        last: AttemptRecord,
        fresh: bool,
        cancellation: asyncio.Event | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        scope = bundle.run.scope
        step = next(item for item in bundle.steps if item.step_id == step_id)
        step_agent = next(a for a in bundle.snapshot.agents if a.agent_id == step.agent_id)
        step_role = (step_agent.role_id, step_agent.role_revision)
        attempts = attempts_of(bundle, step_id)
        invocation = await self._invocation(scope, last.attempt_id)
        if last.reconciliation is None and (
            invocation is None or not receipt_is_settled(invocation)
        ):
            # Without settled evidence (or an explicit reconciliation) the failure class is
            # unknown: never classify it as a retryable PROVIDER failure.
            raise RunnerBlocked("the failed Attempt has no settled invocation evidence")
        klass = failure_class(invocation)
        quota_until = await self._quota_exclusions(bundle)
        limits = await self._effective_run_limits(bundle)
        check = LimitCheck(
            attempts_in_step=len(attempts),
            steps=len(bundle.steps),
            model_turns=await self._model_turns(bundle),
            limits=limits,
        )
        if check.turns_exhausted:
            return await self._end_step(scope, last, limit=True)
        hints = [item for item in (reset_hint(invocation),) if item is not None]
        hints.extend(quota_until.values())
        exclude: set[str] = set(quota_until)
        if fresh and klass == "NOT_STARTED":
            exclude.add(last.profile_id)
        retry_seen_accounts: set[str] = set()
        if klass == "PROVIDER":
            failures = 0
            for item in attempts:
                if (
                    item.outcome == "FAILED"
                    and failure_class(await self._invocation(scope, item.attempt_id)) == "PROVIDER"
                ):
                    failures += 1
            if failures > self._settings.max_unverified_failure_retries:
                return await self._end_step(scope, last, limit=False)
            chosen = step_agent

            async def permitted() -> bool:
                # Live restrictions are re-read from the catalog before the retry, as for any
                # Attempt (D8): a disabled profile or a revoked Role gets no second turn.
                return await agent_permits(self._catalog, chosen, *step_role)

            if self._candidate_admission is not None:
                # Same refusal as selection: no quota observation for a candidate that admission
                # would refuse (for example a Developer whose pinned policy changed).
                retry_profile = next(
                    (p for p in bundle.snapshot.profiles if p.profile_id == chosen.profile_id),
                    None,
                )
                if retry_profile is not None:
                    self._candidate_admission(bundle.snapshot, chosen, retry_profile)
            reading: QuotaReading | QuotaObservationFailure | None = (
                await observe_quota(self._observer, last.profile_id) if await permitted() else None
            )
            if (
                isinstance(reading, QuotaReading)
                and is_eligible(reading)
                and below_margin(reading, self._settings.usage_margin_percent)
                and await permitted()
            ):
                if check.step_attempts_exhausted:
                    return await self._end_step(scope, last, limit=True)
                retry = Selection(agent=chosen, reading=reading)
                return await self._start_attempt(
                    key,
                    head,
                    bundle,
                    step_id,
                    retry,
                    len(attempts) + 1,
                    cancellation,
                    self._build_adapter(key, bundle, retry.agent),
                    process_use_lease,
                )
            # Not verifiably available below the margin: exclude this profile for the round.
            exclude.add(last.profile_id)
            if isinstance(reading, QuotaReading) and reading.observation.reset_at is not None:
                hints.append(reading.observation.reset_at)
            if (
                isinstance(reading, QuotaObservationFailure)
                and reading.account_id_sha256 is not None
            ):
                retry_seen_accounts.add(f"account:{reading.account_id_sha256}")
        prior_observation_failed = (
            isinstance(reading, QuotaObservationFailure) if klass == "PROVIDER" else False
        )
        selection = await self._select(
            bundle,
            exclude_profile_ids=exclude,
            hints=hints,
            seen_accounts=retry_seen_accounts if klass == "PROVIDER" else None,
            role=step_role,
        )
        if isinstance(selection, QuotaObservationFailure):
            return _Next(outcome=await self._observation_failed(head))
        if isinstance(selection, NoEligibleAgent):
            if prior_observation_failed:
                return _Next(outcome=await self._observation_failed(head))
            return _Next(outcome=await self._wait_for_quota(head, selection.reset_hint))
        if selection.agent.agent_id == step.agent_id:
            if check.step_attempts_exhausted:
                return await self._end_step(scope, last, limit=True)
            return await self._start_attempt(
                key,
                head,
                bundle,
                step_id,
                selection,
                len(attempts) + 1,
                cancellation,
                self._build_adapter(key, bundle, selection.agent),
                process_use_lease,
            )
        if check.steps_exhausted:
            return await self._end_step(scope, last, limit=True)
        adapter = self._build_adapter(key, bundle, selection.agent)
        next_step_id = f"step.{len(bundle.steps) + 1}"
        decision = StepDecision(
            kind="SWITCH",
            decided_at=max(self._now(), last.finished_at or last.updated_at),
            next_step_id=next_step_id,
            next_agent_id=selection.agent.agent_id,
            next_description=f"Work on the Task with Agent {selection.agent.agent_id}",
        )
        await self._project(scope, last.attempt_id, decision)
        refreshed = (await self._bundle(scope)).bundle
        return await self._start_attempt(
            key,
            head,
            refreshed,
            next_step_id,
            selection,
            1,
            cancellation,
            adapter,
            process_use_lease,
        )

    async def _end_step(self, scope: RunScope, last: AttemptRecord, *, limit: bool) -> _Next:
        decision = StepDecision(kind="END", end_reason="LIMIT_REACHED" if limit else None)
        await self._project(scope, last.attempt_id, decision)
        return _Next()

    async def _select(
        self,
        bundle: ExecutionBundle,
        *,
        exclude_profile_ids: Collection[str] = (),
        only_agent_id: str | None = None,
        hints: Sequence[datetime] = (),
        attempted_profiles: set[str] | None = None,
        seen_accounts: set[str] | None = None,
        role: tuple[str, int] | None = None,
    ) -> Selection | NoEligibleAgent | QuotaObservationFailure:
        """`role` is (role_id, revision) of a Step's Agent; the default is the runner's Role."""
        role_id, role_revision = role or (self._role_id, self._role_revision(bundle.snapshot))

        async def observe(profile_id: str) -> QuotaReading:
            owner_visit = _OWNER_VISIT.get()
            coordinator = self._owner_operation_coordinator
            if coordinator is None:
                return await self._observer(profile_id)
            if owner_visit is None:
                raise RunnerRefused("process-bound quota observation has no owning Task visit")
            parameters = inspect.signature(self._observer).parameters.values()
            accepts_owner_port = any(
                parameter.name == "owner_process_use_port"
                or parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            accepts_observation_id = any(
                parameter.name == "owner_process_use_observation_id"
                or parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in parameters
            )
            if not accepts_owner_port or not accepts_observation_id:
                raise RunnerRefused("process-bound quota observer does not accept owner requests")
            observation_id = f"quota.observation.{uuid.uuid4().hex}"

            async def observe_child(port: Any) -> QuotaReading:
                return await self._observer(
                    profile_id,
                    owner_process_use_port=port,
                    owner_process_use_observation_id=observation_id,
                )  # type: ignore[call-arg]

            return await coordinator.run_quota(
                QuotaOwnerOperation(
                    task_key=owner_visit.key,
                    observation_id=observation_id,
                    profile_id=profile_id,
                ),
                task_lock=owner_visit.task_lock,
                lease=cast(Any, owner_visit.lease),
                child=observe_child,
            )

        return await select_agent(
            self._catalog,
            bundle.snapshot,
            observe,
            role_id=role_id,
            role_revision=role_revision,
            exclude_profile_ids=tuple(exclude_profile_ids),
            only_agent_id=only_agent_id,
            hints=tuple(hints),
            attempted_profiles=attempted_profiles,
            seen_accounts=seen_accounts,
            candidate_admission=self._candidate_admission,
        )

    async def _quota_exclusions(self, bundle: ExecutionBundle) -> dict[str, datetime]:
        """Profiles of this Run's QUOTA-failed Attempts that are still excluded, with the due time.

        History-derived, so a later owner visit or process keeps the exclusion that a single
        runner call used to hold in memory. Due time: the reset hint plus the check delay when
        the hint lay after the failure, else the failure time plus the back-off. After it the
        profile is eligible again, but only through a fresh observation.
        """
        now = self._now()
        scope = bundle.run.scope
        until: dict[str, datetime] = {}
        for item in bundle.attempts:
            if item.outcome != "FAILED":
                continue
            invocation = await self._invocation(scope, item.attempt_id)
            if failure_class(invocation) != "QUOTA":
                continue
            finished = item.finished_at or item.updated_at
            hint = reset_hint(invocation)
            if hint is not None and hint > finished:
                due = hint + timedelta(seconds=self._settings.quota_check_delay_seconds)
            else:
                due = finished + timedelta(seconds=self._settings.quota_backoff_seconds)
            if now < due:
                until[item.profile_id] = max(until.get(item.profile_id, due), due)
        return until

    async def _observation_backoff(self, head: StoredTaskRecord) -> _Next | None:
        """A RUNNING Task whose quota observation just failed waits for its retry time."""
        if head.task.state != "RUNNING":
            return None
        retry = await self._observation_retry(head.key)
        if retry is None or self._now() >= retry.next_retry_at:
            return None
        return _Next(
            outcome=RunnerOutcome(
                status="OBSERVATION_FAILED",
                task_state=head.task.state,
                detail="Quota observation back-off has not elapsed.",
            )
        )

    async def _observation_failed(self, head: StoredTaskRecord) -> RunnerOutcome:
        if head.task.state in {"WAITING_FOR_QUOTA", "RUNNING"}:
            try:
                await self._call(
                    self._observation_retries.record_failure,
                    head.key.project_id,
                    head.key.task_id,
                    self._now(),
                    self._settings,
                )
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise RunnerBlocked("quota observation retry schedule is unavailable") from error
        return RunnerOutcome(
            status="OBSERVATION_FAILED",
            task_state=head.task.state,
            detail="Quota observation failed or was unresolved.",
        )

    async def _wait_for_quota(self, head: StoredTaskRecord, hint: datetime | None) -> RunnerOutcome:
        """Wait for quota: record the queryable wait first, then move the Task.

        The wait record (earliest reset hint, next check time, back-off) is written before the
        Task state so a crash between the two never hides a waiting Task; every call refreshes it
        (an unknown observation backs off, a usable future hint is checked just after it).
        """
        now = self._now()
        previous = await self._call(self._waits.get, head.key.project_id, head.key.task_id)
        next_check, unknown = plan_next_check(
            now, hint, 0 if previous is None else previous.unknown_count, self._settings
        )
        await self._call(
            self._waits.record,
            QuotaWait(
                project_id=head.key.project_id,
                task_id=head.key.task_id,
                reset_hint=hint,
                next_check_at=next_check,
                observed_at=now,
                unknown_count=unknown,
            ),
        )
        await self._call(self._observation_retries.remove, head.key.project_id, head.key.task_id)
        reason = (
            "No eligible Agent; earliest reset hint " + hint.isoformat()
            if hint is not None
            else "No eligible Agent; no reset hint"
        )
        if head.task.state != "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "WAITING_FOR_QUOTA", reason)
        return RunnerOutcome(
            status="WAITING_FOR_QUOTA",
            task_state="WAITING_FOR_QUOTA",
            reset_hint=hint,
            detail=reason,
            next_check_at=next_check,
        )

    # ---- one Attempt --------------------------------------------------------------------

    def _build_adapter(
        self, key: TaskKey, bundle: ExecutionBundle, agent: AgentDefinition
    ) -> ProviderAdapter:
        """One adapter instance per Attempt, guarded before any record exists.

        A refusal (a TEST_ONLY snapshot with a non-fake adapter, a provider mismatch) leaves no
        Step or Attempt behind: callers build the adapter right after the selection.
        """
        snapshot = bundle.snapshot
        profile = next(item for item in snapshot.profiles if item.profile_id == agent.profile_id)
        owner_visit = _OWNER_VISIT.get()
        owner_port = None
        if self._owner_operation_coordinator is not None and owner_visit is not None:
            owner_visit.task_lock.revalidate(owner_visit.key)
            owner_port = self._owner_operation_coordinator.port
        adapter = self._adapter_factory(
            AdapterContext(
                task_key=key,
                agent=agent,
                profile=profile,
                workspace_resolver=self._resolver(key.task_id),
                snapshot=snapshot,
                owner_process_use_port=cast(ProductOwnerRequestPort | None, owner_port),
            )
        )
        if not isinstance(adapter, FakeProviderAdapter):
            require_product_snapshot(self._catalog, snapshot)
        if adapter.capabilities.provider.provider_id != agent.provider_id:
            raise RunnerRefused("the adapter provider does not match the selected Agent")
        return adapter

    async def _start_attempt(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        step_id: str,
        selection: Selection,
        number: int,
        cancellation: asyncio.Event | None,
        adapter: ProviderAdapter,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        scope = bundle.run.scope
        snapshot = bundle.snapshot
        provider = adapter.capabilities.provider
        if head.task.state == "WAITING_FOR_APPROVAL" or head.review is not None:
            # WAITING_FOR_APPROVAL may transition to RUNNING, but that is not dispatch authority.
            raise RunnerRefused("no dispatch while the Task awaits or holds the user's review")
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "An Agent is eligible again.")
        await self._call(self._observation_retries.remove, head.key.project_id, head.key.task_id)

        step_ordinal = next(i for i, s in enumerate(bundle.steps, 1) if s.step_id == step_id)
        attempt_id = f"attempt.{step_ordinal}.{number}"
        request_id = f"request.{step_ordinal}.{number}"
        target = with_attempt(
            bundle, step_id=step_id, attempt_id=attempt_id, number=number, now=self._now()
        )
        await self._write_bundle(scope, await self._revision(scope), target)
        attempt = next(item for item in target.attempts if item.attempt_id == attempt_id)
        previous = bundle.attempts[-1].attempt_id if bundle.attempts else None
        request = await self._build_request(
            key, target, attempt, request_id, provider, previous, step_ordinal
        )
        plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
        await self._call(self._invocations.register_invocation, plan)
        dispatch_port = self._dispatch_handoff
        handoff_requested = False
        dispatch_marked = False

        async def mark_dispatched() -> None:
            nonlocal dispatch_marked
            await self._call(self._invocations.mark_dispatched, plan.key)
            dispatch_marked = True

        keywords: dict[str, Any] = {
            "cancellation": cancellation,
            "authorizer": self._authorizer,
            "actions": plan.actions,
        }
        adapter_parameters = inspect.signature(adapter.execute).parameters
        if "action_journal" in adapter_parameters:
            keywords["action_journal"] = InvocationActionJournal(self._invocations, plan.key)
        if "session_binding_journal" in adapter_parameters:
            keywords["session_binding_journal"] = InvocationSessionBindingJournal(
                self._invocations, plan.key
            )
        if dispatch_port is None:
            await mark_dispatched()
        else:
            accepts_handoff = "dispatch_handoff" in adapter_parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD
                for parameter in adapter_parameters.values()
            )
            if not accepts_handoff:
                raise RunnerRefused("the adapter does not support the owner dispatch handoff")

            async def dispatch_handoff(send: Callable[[], Awaitable[Any]]) -> Any:
                nonlocal handoff_requested
                handoff_requested = True
                assert self._dispatch_generation is not None
                return await dispatch_port.handoff(
                    self._dispatch_generation, plan.key, mark_dispatched, send
                )

            keywords["dispatch_handoff"] = dispatch_handoff
        try:
            # An adapter cannot claim NOT_STARTED: only the runner records that kind.
            owner_visit = _OWNER_VISIT.get()
            if self._owner_operation_coordinator is not None and owner_visit is not None:
                if owner_visit.key != key or owner_visit.lease is not process_use_lease:
                    raise RunnerRefused("owner operation context differs from the Task visit")

                async def execute_child(_port: Any) -> Any:
                    return await adapter.execute(request, snapshot, attempt, **keywords)

                plan_digest = invocation_plan_digest(plan)
                operation = TaskOwnerOperation(
                    task_key=key,
                    invocation_key=plan.key,
                    attempt_id=attempt_id,
                    plan_digest=plan_digest,
                    profile_id=attempt.profile_id,
                )
                raw_response = await self._owner_operation_coordinator.run_task(
                    operation,
                    task_lock=owner_visit.task_lock,
                    lease=cast(Any, process_use_lease),
                    child=execute_child,
                )
            else:
                raw_response = await adapter.execute(request, snapshot, attempt, **keywords)
            response = normalize_adapter_result(raw_response)
            if self._dispatch_handoff is not None and not dispatch_marked:
                invocation = await self._invocation(scope, attempt_id)
                retired = await self._retire_undispatched(
                    key, head, target, attempt, invocation, process_use_lease
                )
                if handoff_requested:
                    return _Next(
                        outcome=RunnerOutcome(
                            status="DISPATCH_FENCED",
                            task_state=head.task.state,
                            detail="the owner generation refused provider request submission",
                        )
                    )
                return retired
        except DispatchNotStarted as error:
            invocation = await self._invocation(scope, attempt_id)
            if invocation is None or invocation.phase == "PLANNED":
                finished = await self._retire_undispatched(
                    key, head, target, attempt, invocation, process_use_lease
                )
            else:
                response = not_started_response(
                    request, now=self._now(), contained=True, code="HANDOFF_NOT_STARTED"
                )
                await self._call(self._invocations.record_response, plan.key, response)
                finished = await self._finish_attempt(
                    key, head, scope, attempt_id, process_use_lease
                )
            if handoff_requested and not dispatch_marked:
                return _Next(
                    outcome=RunnerOutcome(
                        status="DISPATCH_FENCED",
                        task_state=head.task.state,
                        detail=str(error)
                        or "the owner generation refused provider request submission",
                    )
                )
            return finished
        except DispatchAmbiguous as error:
            logger.warning("provider request handoff is ambiguous (%s)", type(error).__name__)
            invocation = await self._invocation(scope, attempt_id)
            if invocation is None or invocation.phase == "PLANNED":
                raise RunnerConflict("ambiguous handoff has no durable dispatch marker") from error
            recovery = await self._recover_attempt(
                key, head, scope, attempt_id, invocation, head.task.state, process_use_lease
            )
            if recovery.outcome is not None:
                return _Next(outcome=recovery.outcome)
            current = await self._head(key)
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=current.task.state,
                    detail="provider request handoff was ambiguous; recovery must be rechecked",
                )
            )
        except self._settings.non_provider_errors as error:
            if self._dispatch_handoff is not None and not dispatch_marked:
                invocation = await self._invocation(scope, attempt_id)
                return await self._retire_undispatched(
                    key, head, target, attempt, invocation, process_use_lease
                )
            response = not_started_response(
                request,
                now=self._now(),
                contained=containment_proven(error),
                code=str(getattr(error, "code", "NON_PROVIDER_FAILURE")),
            )
        except Exception as error:
            # The invocation stays DISPATCHED without a receipt: ambiguous, never retried here.
            logger.warning("adapter raised %s after dispatch", type(error).__name__)
            return _Next()
        await self._call(self._invocations.record_response, plan.key, response)
        return await self._finish_attempt(key, head, scope, attempt_id, process_use_lease)

    async def _build_request(
        self,
        key: TaskKey,
        bundle: ExecutionBundle,
        attempt: AttemptRecord,
        request_id: str,
        provider: Any,
        previous_attempt_id: str | None,
        step_ordinal: int,
    ) -> ProviderExecutionRequest:
        """The provider request of one Attempt (`bundle` already holds the Attempt)."""
        snapshot = bundle.snapshot
        continuation = await self._continuation(
            key, bundle.run.scope, step_ordinal, attempt.attempt_number, previous_attempt_id
        )
        role_input = await self._workflow_instruction_input(bundle, attempt.agent_id)
        if role_input:
            continuation = f"{continuation}\n\n{role_input}".strip()
        return ProviderExecutionRequest(
            request_id=request_id,
            snapshot_id=snapshot.snapshot_id,
            scope=bundle.run.scope,
            step_id=attempt.step_id,
            attempt_id=attempt.attempt_id,
            agent_id=attempt.agent_id,
            profile_id=attempt.profile_id,
            provider=provider,
            instructions=build_instructions(
                snapshot,
                bundle.task,
                agent_id=attempt.agent_id,
                continuation=continuation,
            ),
            workspace_ref=snapshot.project.workspace_ref,
            timeout_seconds=self._settings.attempt_timeout_seconds,
            required_capability_ids=self._settings.required_capability_ids,
        )

    async def _finish_attempt(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        scope: RunScope,
        attempt_id: str,
        process_use_lease: _ProcessUseLease | None = None,
        *,
        admission: tuple[_ProcessUseLease, str] | None = None,
    ) -> _Next:
        """After a retained receipt: live Actions into the Run, workspace checkpoint, projection."""

        async def admitted(operation: Callable[[], Awaitable[T]]) -> T:
            if admission is None:
                return await operation()
            return await self._admitted(admission[0], admission[1], operation)

        invocation = await self._invocation(scope, attempt_id)
        if invocation is None or invocation.receipt is None:
            raise RunnerConflict("the Attempt has no retained receipt to finish")
        if not receipt_is_settled(invocation):
            return await self._recover_attempt(
                key, head, scope, attempt_id, invocation, head.task.state, process_use_lease
            )
        await self._sync_live_actions(scope, attempt_id, invocation, admission=admission)
        await self._checkpoint(key.task_id, f"Checkpoint after {attempt_id}")
        result = invocation.receipt.response.exchange.result
        assert result is not None
        if result.outcome == "FAILED":
            await admitted(lambda: self._project(scope, attempt_id, StepDecision(kind="CONTINUE")))
            return _Next(fresh_failure=attempt_id)
        await admitted(lambda: self._project(scope, attempt_id, StepDecision(kind="END")))
        return _Next()

    async def _resolve_inflight(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        attempt: AttemptRecord,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        """An unfinished Attempt after an interruption: retire it, recover it or finish it.

        Never dispatches: an invocation that reached DISPATCHED is never re-dispatched. Which
        crash window we are in is read from the invocation phase, the journal and the Run.
        """
        scope = bundle.run.scope
        invocation = await self._invocation(scope, attempt.attempt_id)
        if invocation is None or invocation.phase == "PLANNED":
            return await self._retire_undispatched(
                key, head, bundle, attempt, invocation, process_use_lease
            )
        if invocation.phase == "DISPATCHED":
            return await self._recover_attempt(
                key,
                head,
                scope,
                attempt.attempt_id,
                invocation,
                head.task.state,
                process_use_lease,
            )
        return await self._finish_attempt(key, head, scope, attempt.attempt_id, process_use_lease)

    async def _retire_undispatched(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        bundle: ExecutionBundle,
        attempt: AttemptRecord,
        invocation: ProviderInvocationRecord | None,
        process_use_lease: _ProcessUseLease | None = None,
        *,
        admission: tuple[_ProcessUseLease, str] | None = None,
    ) -> _Next:
        """Retire an Attempt whose Task turn provably never reached the dispatch handoff.

        For owner-mediated Codex execution, the adapter can start and send setup RPCs such as
        thread/start before the generation handoff records the Task-turn marker immediately before
        turn/start. PLANNED therefore proves no Task turn was submitted, not that the adapter made
        no provider request or that no provider-side session/resource effect occurred. A lost
        thread/start acknowledgement may leave a session without a retained ID; its provider-side
        billing/session result is not represented here. The synthetic result records no Task turn
        or observed Task-action effects. The accepted stores offer no "retire a planned invocation"
        path, so the runner uses the accepted ones in order: register (when the crash came before
        it), mark dispatched, record the not-started response, then the normal receipt projection.
        The result is FAILED, effects NONE, no start time, and no Task turn. The profile is not
        blamed: the next decision does not exclude it. A crash between the turn marker and its
        response leaves the invocation DISPATCHED without a receipt; that window is ambiguous and
        takes the UNKNOWN path (fail closed), never a retry.
        """

        async def admitted(operation: Callable[[], Awaitable[T]]) -> T:
            if admission is None:
                return await operation()
            return await self._admitted(admission[0], admission[1], operation)

        scope = bundle.run.scope
        step_ordinal = next(
            i for i, s in enumerate(bundle.steps, 1) if s.step_id == attempt.step_id
        )
        if invocation is None:
            agent = next(
                item for item in bundle.snapshot.agents if item.agent_id == attempt.agent_id
            )
            adapter = self._build_adapter(key, bundle, agent)
            index = next(
                i for i, a in enumerate(bundle.attempts) if a.attempt_id == attempt.attempt_id
            )
            previous = bundle.attempts[index - 1].attempt_id if index > 0 else None
            request = await self._build_request(
                key,
                bundle,
                attempt,
                f"request.{step_ordinal}.{attempt.attempt_number}",
                adapter.capabilities.provider,
                previous,
                step_ordinal,
            )
            plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
            self._require_journal_rows(bundle, attempt.attempt_id, plan, ())
            invocation = await admitted(
                lambda: self._call(self._invocations.register_invocation, plan)
            )
        entries = await self._live_entries(scope, attempt.attempt_id, invocation)
        if entries:
            raise RunnerConflict("an undispatched invocation holds journal rows")
        self._require_journal_rows(bundle, attempt.attempt_id, invocation.plan, entries)
        await admitted(lambda: self._call(self._invocations.mark_dispatched, invocation.plan.key))
        response = not_started_response(
            invocation.plan.request,
            now=max(self._now(), attempt.created_at),
            contained=True,
            code="NEVER_DISPATCHED",
        )
        await admitted(
            lambda: self._call(self._invocations.record_response, invocation.plan.key, response)
        )
        finished = await self._finish_attempt(
            key,
            head,
            scope,
            attempt.attempt_id,
            process_use_lease,
            admission=admission,
        )
        # Retiring an undispatched Attempt says nothing about the profile: no fresh exclusion.
        return _Next(outcome=finished.outcome)

    async def _recover_attempt(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        scope: RunScope,
        attempt_id: str,
        invocation: ProviderInvocationRecord,
        task_state: TaskState | None,
        process_use_lease: _ProcessUseLease | None = None,
    ) -> _Next:
        """Resolve outside admission, then validate the proof and write under admission."""
        typed_proof: ProcessBoundaryProofV2 | None = None
        if self._boundary_v2 is not None:
            fresh_bundle = (await self._bundle(scope)).bundle
            attempt = next(
                (item for item in fresh_bundle.attempts if item.attempt_id == attempt_id),
                None,
            )
            fresh_invocation = await self._invocation(scope, attempt_id)
            if attempt is None or fresh_invocation is None:
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail="the Attempt process boundary has no current invocation facts",
                    ),
                    process_boundary="UNPROVEN",
                )
            typed_proof = await self._prove_boundary_v2(scope, attempt, fresh_invocation)
            if typed_proof is None or typed_proof.empty is not True:
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail="the Attempt process boundary is not proven empty",
                    ),
                    process_boundary="UNPROVEN",
                )
            invocation = fresh_invocation
        if self._boundary_v2 is not None and process_use_lease is not None:
            assert self._process_use_generation is not None
            try:
                async with process_use_lease.admission(self._process_use_generation):
                    return await self._run_deferred_cancellation_phase(
                        self._recover_attempt_after_admission(
                            key, head, scope, attempt_id, invocation, task_state, typed_proof
                        )
                    )
            except ProductProcessUseGateError:
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail="generation process-use admission closed before proof consumption",
                    ),
                    process_boundary="UNPROVEN",
                )
        if self._boundary_proof_consumer_v2 is not None:
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=task_state or head.task.state,
                    detail="typed process boundary proof has no admitted generation lease",
                ),
                process_boundary="UNPROVEN",
            )
        return await self._recover_attempt_after_admission(
            key, head, scope, attempt_id, invocation, task_state, typed_proof
        )

    async def _recover_attempt_after_admission(
        self,
        key: TaskKey,
        head: StoredTaskRecord,
        scope: RunScope,
        attempt_id: str,
        invocation: ProviderInvocationRecord,
        task_state: TaskState | None,
        typed_proof: ProcessBoundaryProofV2 | None = None,
    ) -> _Next:
        """An interrupted Attempt (DISPATCHED without a receipt, or an unsettled receipt).

        Without a process-boundary port the Attempt is only parked as UNKNOWN (Task RECOVERING)
        and nothing resolves it but an explicit `reconcile_attempt`. With the port the order is:
        prove the profile's boundary empty (no write when it is not proven), close the Attempt as
        UNKNOWN and copy the missing journal rows in ONE bundle write, move the Task to
        RECOVERING, checkpoint the workspace, and record the RUNNER reconciliation only when no
        authorized action (journaled ALLOW or planned) has an unknown outcome; otherwise stop in
        RECOVERING for the user. After a reconciliation the Task continues under the normal
        rules (a RECOVERING Task is moved back to RUNNING by `run`). Never re-dispatches.
        """
        bundle = (await self._bundle(scope)).bundle
        attempt = next(item for item in bundle.attempts if item.attempt_id == attempt_id)
        if self._boundary_v2 is not None:
            fresh_invocation = await self._invocation(scope, attempt_id)
            boundary_request = self._process_boundary_request_v2(scope, attempt, fresh_invocation)
            if (
                fresh_invocation is None
                or boundary_request is None
                or not self._valid_process_boundary_proof_v2(typed_proof, boundary_request)
            ):
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail="the Attempt process boundary proof no longer matches current facts",
                    ),
                    process_boundary="UNPROVEN",
                )
            assert typed_proof is not None
            if not await self._consume_boundary_proof_v2(boundary_request, typed_proof):
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail="the Attempt process boundary issuer refused proof consumption",
                    ),
                    process_boundary="UNPROVEN",
                )
            invocation = fresh_invocation
        detail = (
            "a dispatched Attempt has no retained response"
            if invocation.phase == "DISPATCHED"
            else "the Attempt outcome is unknown"
        )
        if self._automatic_fixed_fake_boundary:
            runner_request = invocation.plan.request
            if (
                invocation.key.scope != scope
                or invocation.key.attempt_id != attempt_id
                or runner_request.scope != scope
                or runner_request.attempt_id != attempt_id
                or runner_request.agent_id != attempt.agent_id
                or runner_request.profile_id != attempt.profile_id
                or runner_request.provider != FakeProviderAdapter.identity
                or attempt.provider_id != FakeProviderAdapter.identity.provider_id
            ):
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail=(
                            detail
                            + "; retained invocation does not prove the fixed fake adapter identity"
                        ),
                    ),
                    process_boundary="UNPROVEN",
                )
        if self._boundary_v2 is not None:
            if typed_proof is None or typed_proof.empty is not True:
                return _Next(
                    outcome=RunnerOutcome(
                        status="RECOVERING",
                        task_state=task_state or head.task.state,
                        detail=detail + "; the Attempt process boundary is not proven empty",
                    ),
                    process_boundary="UNPROVEN",
                )
        elif self._boundary is None:
            projection = await self._project(scope, attempt_id, StepDecision(kind="CONTINUE"))
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=projection.task_state or "RECOVERING",
                    detail=detail + "; no process boundary is configured",
                ),
                process_boundary="UNPROVEN",
            )
        proof = (
            BoundaryProof(empty=True, detail=typed_proof.detail)
            if typed_proof is not None
            else await self._prove_boundary(attempt.profile_id)
        )
        if proof is None or not proof.empty:
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state=task_state or head.task.state,
                    detail=detail
                    + "; the profile process boundary is not proven empty"
                    + ("" if proof is None or not proof.detail else f" ({proof.detail[:200]})"),
                ),
                process_boundary="UNPROVEN",
            )
        # The processes are gone: the journal can no longer grow. Read it now.
        entries = await self._live_entries(scope, attempt_id, invocation)
        self._require_journal_rows(bundle, attempt_id, invocation.plan, entries)
        stored = await self._bundle(scope)
        intents = tuple(
            (entry.intent, entry.recorded_at) for entry in entries if entry.kind == "INTENT"
        )
        target = with_unknown_attempt(stored.bundle, attempt_id, intents, self._now())
        if target != stored.bundle:
            await self._write_bundle(scope, stored.storage_revision, target)
        await self._project(scope, attempt_id, StepDecision(kind="CONTINUE"))
        await self._checkpoint(key.task_id, f"Checkpoint after crash {attempt_id}")
        unknown = unknown_outcome_action_ids(invocation, entries)
        if unknown:
            return _Next(
                outcome=RunnerOutcome(
                    status="RECOVERING",
                    task_state="RECOVERING",
                    detail="an authorized action has an unknown outcome; the user must reconcile",
                ),
                process_boundary="PROVEN_EMPTY",
            )
        await self._reconcile_locked(
            key,
            attempt_id,
            actor_kind="RUNNER",
            actor_id="runner",
            reason=(
                "Process boundary proven empty after an interruption; workspace checkpointed; "
                "no authorized action has an unknown outcome."
            ),
            confining_rules=(),
        )
        return _Next()

    async def _prove_boundary(self, profile_id: str) -> BoundaryProof | None:
        assert self._boundary is not None
        try:
            proof = await self._boundary(profile_id)
        except Exception as error:  # fail closed
            logger.warning("process boundary check failed (%s)", _exception_chain(error))
            return None
        return proof if isinstance(proof, BoundaryProof) else None

    async def _prove_boundary_v2(
        self,
        scope: RunScope,
        attempt: AttemptRecord,
        invocation: ProviderInvocationRecord | None,
    ) -> ProcessBoundaryProofV2 | None:
        if self._boundary_v2 is None or self._boundary_context is None or invocation is None:
            return None
        typed_request = self._process_boundary_request_v2(scope, attempt, invocation)
        if typed_request is None:
            return None
        try:
            proof = await self._boundary_v2(typed_request)
        except Exception as error:  # fail closed; a typed port never falls back to the legacy one
            logger.warning("typed process boundary check failed (%s)", _exception_chain(error))
            return None
        return proof if self._valid_process_boundary_proof_v2(proof, typed_request) else None

    async def _consume_boundary_proof_v2(
        self,
        request: ProcessBoundaryRequest,
        proof: ProcessBoundaryProofV2,
    ) -> bool:
        consumer = self._boundary_proof_consumer_v2
        if consumer is None:
            return True
        try:
            consumed = await consumer(request, proof)
        except Exception as error:
            logger.warning(
                "typed process boundary proof consumption failed (%s)", type(error).__name__
            )
            return False
        return consumed is True

    def _process_boundary_request_v2(
        self,
        scope: RunScope,
        attempt: AttemptRecord,
        invocation: ProviderInvocationRecord | None,
    ) -> ProcessBoundaryRequest | None:
        if self._boundary_v2 is None or self._boundary_context is None or invocation is None:
            return None
        request = invocation.plan.request
        key = invocation.key
        if (
            key.scope != scope
            or key.attempt_id != attempt.attempt_id
            or key.request_id != request.request_id
            or request.scope != scope
            or request.attempt_id != attempt.attempt_id
            or request.profile_id != attempt.profile_id
            or request.provider.provider_id != attempt.provider_id
        ):
            return None
        return ProcessBoundaryRequest(
            context=self._boundary_context,
            provider_id=attempt.provider_id,
            profile_id=attempt.profile_id,
            invocation_key=key,
        )

    @staticmethod
    def _valid_process_boundary_proof_v2(proof: object, request: ProcessBoundaryRequest) -> bool:
        if (
            type(proof) is not ProcessBoundaryProofV2
            or proof.request != request
            or proof.empty is not True
            or type(proof.process_use_id) is not str
            or not proof.process_use_id
            or type(proof.unit_name) is not str
            or not proof.unit_name
        ):
            return False
        return True

    async def _validate_fresh_typed_proof(
        self,
        key: TaskKey,
        attempt_id: str,
        proof: ProcessBoundaryProofV2 | None,
    ) -> bool:
        if proof is None or self._boundary_v2 is None:
            return False
        head = await self._head(key)
        if head.current_run is None:
            return False
        stored = await self._bundle(head.current_run)
        attempt = next(
            (item for item in stored.bundle.attempts if item.attempt_id == attempt_id),
            None,
        )
        if attempt is None:
            return False
        invocation = await self._invocation(head.current_run, attempt_id)
        request = self._process_boundary_request_v2(head.current_run, attempt, invocation)
        if request is None or not self._valid_process_boundary_proof_v2(proof, request):
            return False
        assert invocation is not None
        entries = await self._live_entries(head.current_run, attempt_id, invocation)
        try:
            self._require_journal_rows(stored.bundle, attempt_id, invocation.plan, entries)
        except (RunnerBlocked, RunnerConflict, RunnerRefused):
            return False
        assert request is not None
        return await self._consume_boundary_proof_v2(request, proof)

    async def _live_entries(
        self, scope: RunScope, attempt_id: str, invocation: ProviderInvocationRecord
    ) -> tuple[LiveActionEntry, ...]:
        if invocation.plan.live_actions == "NONE":
            return ()
        return await self._call(self._invocations.get_live_actions_for_attempt, scope, attempt_id)

    @staticmethod
    def _require_journal_rows(
        bundle: ExecutionBundle,
        attempt_id: str,
        plan: ProviderInvocationPlan,
        entries: tuple[LiveActionEntry, ...],
    ) -> None:
        """A Run Action without a journal row is a CONFLICT that blocks the Task (D3)."""
        orphans = unjournaled_action_ids(bundle, attempt_id, plan.actions, entries)
        if orphans:
            raise RunnerConflict(
                "a Run action has no journal row (conflict); the Task is blocked: "
                + ", ".join(orphans[:5])
            )

    async def _sync_live_actions(
        self,
        scope: RunScope,
        attempt_id: str,
        invocation: ProviderInvocationRecord,
        *,
        admission: tuple[_ProcessUseLease, str] | None = None,
    ) -> None:
        """Copy journaled live intents missing from the Run (the journal wins).

        A Run Action that is neither planned nor journaled is a conflict that blocks the Task.
        """
        entries = await self._live_entries(scope, attempt_id, invocation)
        self._require_journal_rows(
            (await self._bundle(scope)).bundle, attempt_id, invocation.plan, entries
        )
        if invocation.plan.live_actions == "NONE":
            return
        created: dict[str, datetime] = {}
        assert invocation.receipt is not None
        for record in invocation.receipt.response.actions:
            created[record.intent.action_id] = record.created_at
        intents = tuple(
            (entry.intent, created.get(entry.intent.action_id, entry.recorded_at))
            for entry in entries
            if entry.kind == "INTENT"
        )
        stored = await self._bundle(scope)
        target = with_live_actions(stored.bundle, attempt_id, intents)
        if target != stored.bundle:
            if admission is None:
                await self._write_bundle(scope, stored.storage_revision, target)
            else:
                await self._admitted(
                    admission[0],
                    admission[1],
                    lambda: self._write_bundle(scope, stored.storage_revision, target),
                )

    async def _continuation(
        self,
        key: TaskKey,
        scope: RunScope,
        step_ordinal: int,
        number: int,
        previous: str | None,
    ) -> str:
        """Workspace state and the previous final message for a later Attempt or Step (D9)."""
        if step_ordinal == 1 and number == 1:
            return ""
        try:
            inspection = await self._call(self._workspaces.inspect, key.task_id)
        except (WorkspaceError, OSError) as error:
            raise RunnerConflict("workspace checkpoint inspection failed") from error
        lines = ["Continuation of earlier work on this Task."]
        if inspection.commits.strip():
            lines.append("Commits on the Task branch:\n" + inspection.commits.strip())
        if inspection.diff_stat.strip():
            lines.append("Diff stat against the base:\n" + inspection.diff_stat.strip())
        if inspection.diff.strip():
            lines.append("Diff against the base:\n" + inspection.diff.strip())
        if inspection.diff_truncated:
            lines.append("Diff against the base was truncated to the workspace inspection limit.")
        if previous is not None:
            message = final_message(await self._invocation(scope, previous)).strip()
            if message:
                lines.append("Final message of the previous Attempt:\n" + message[:4096])
        return "\n\n".join(lines)

    # ---- result and review --------------------------------------------------------------

    def inspect_drupal_rest_removals(
        self, key: TaskKey, target_commit: str, candidate_commit: str
    ) -> DrupalRolloutReview:
        """Run the explicit committed Drupal rollout check for this runner's Project."""
        if not isinstance(key, TaskKey) or key.project_id != self._project_id:
            raise RunnerRefused("the Task does not belong to this runner's Project")
        return review_drupal_rest_removals(
            self._workspaces, key.task_id, target_commit, candidate_commit
        )

    async def _publish_result(
        self, key: TaskKey, head: StoredTaskRecord, bundle: ExecutionBundle
    ) -> RunnerOutcome:
        if not head.task.result_artifact_refs:
            await self._publish_change_report(key, bundle, _RESULT_ARTIFACT_ID)
            head = await self._head(key)
        if head.task.state != "WAITING_FOR_APPROVAL":
            await self._set_task_state(
                head, "WAITING_FOR_APPROVAL", "Result published; awaiting the user's review."
            )
        return RunnerOutcome(status="WAITING_FOR_APPROVAL", task_state="WAITING_FOR_APPROVAL")

    async def _publish_change_report(
        self, key: TaskKey, bundle: ExecutionBundle, artifact_id: str
    ) -> None:
        """Publish the change report of the last Attempt as a RESULT artifact (idempotent)."""
        scope = bundle.run.scope
        inspection = await self._call(self._workspaces.inspect, key.task_id)
        last_attempt = bundle.attempts[-1]
        message = final_message(await self._invocation(scope, last_attempt.attempt_id))
        try:
            report = ProductChangeReport(
                project_id=key.project_id,
                task_id=key.task_id,
                branch_name=inspection.branch,
                base_commit_id=inspection.base_commit,
                head_commit_id=inspection.head_commit,
                diff_stat=inspection.diff_stat,
                final_message=message,
            )
            content = encode_change_report(report)
        except (ValidationError, ValueError) as error:
            raise RunnerConflict("the change report cannot be formed") from error
        digest = hashlib.sha256(content).hexdigest()
        record = ArtifactRecord(
            artifact_id=artifact_id,
            scope=scope,
            locator=artifact_locator(digest),
            content_sha256=digest,
            byte_count=len(content),
            media_type=_JSON_MEDIA_TYPE,
            # A repeat after a crash must rebuild the identical record: keep the stored stamp.
            created_at=self._stored_created_at(bundle, artifact_id)
            or max(self._now(), bundle.run.created_at),
        )
        await self._call(
            functools.partial(
                publish_result_artifact,
                record,
                content,
                task_key=key,
                task_store=self._tasks,
                execution_store=self._execution,
                content_store=self._content,
                invocation_history=self._invocations,
                clock=self._clock,
            )
        )

    async def _finish_review(
        self,
        key: TaskKey,
        *,
        admission: tuple[_ProcessUseLease, str] | None = None,
    ) -> RunnerOutcome:
        """From a stored decision: back to RUNNING, report, Run end, closure. Never dispatches."""

        async def admitted(operation: Callable[[], Awaitable[T]]) -> T:
            if admission is None:
                return await operation()
            return await self._admitted(admission[0], admission[1], operation)

        head = await self._head(key)
        review = head.review
        if review is None or head.current_run is None:
            raise RunnerConflict("no stored review decision to finish")
        scope = head.current_run
        if head.task.state in _TERMINAL:
            return RunnerOutcome(status="CLOSED", task_state=head.task.state)
        if head.task.state in {"WAITING_FOR_APPROVAL", "WAITING_FOR_QUOTA"}:
            await admitted(
                lambda: self._set_task_state(head, "RUNNING", "Review decision stored; closing.")
            )
            head = await self._head(key)
        declared = {item.artifact_id for item in head.task.validation_artifact_refs}
        if _REVIEW_ARTIFACT_ID not in declared:
            digest = product_task_input_sha256(head.task)
            report = UserReviewReport(
                project_id=key.project_id,
                task_id=key.task_id,
                snapshot_id=head.task.snapshot_id,
                task_input_sha256=digest,
                plan=UserReviewPlan(task_input_sha256=digest),
                decision=review.decision,
                actor_id=review.actor_id,
                decided_at=review.decided_at,
                result_artifact=review.result_artifact,
                result_artifact_sha256=review.result_artifact_sha256,
                head_commit_id=review.head_commit_id,
            )
            review_bundle = (await self._bundle(scope)).bundle
            created_at = self._stored_created_at(review_bundle, _REVIEW_ARTIFACT_ID) or max(
                self._now(), review.decided_at
            )
            await admitted(
                lambda: self._call(
                    functools.partial(
                        publish_review_report,
                        report,
                        artifact_id=_REVIEW_ARTIFACT_ID,
                        created_at=created_at,
                        task_key=key,
                        task_store=self._tasks,
                        execution_store=self._execution,
                        content_store=self._content,
                        invocation_history=self._invocations,
                        clock=self._clock,
                    )
                )
            )
        await admitted(
            lambda: self._call(
                functools.partial(
                    end_product_run,
                    scope,
                    RunDecision(state="COMPLETED", decided_at=self._now()),
                    execution_store=self._execution,
                    task_store=self._tasks,
                )
            )
        )
        return await admitted(lambda: self._close_latest(key))

    # ---- ending ------------------------------------------------------------------------

    @staticmethod
    def _stored_created_at(bundle: ExecutionBundle, artifact_id: str) -> datetime | None:
        """The stamp of an artifact record the Run already holds (idempotent re-publication)."""
        found = next((item for item in bundle.artifacts if item.artifact_id == artifact_id), None)
        return None if found is None else found.created_at

    async def _end_run_and_close(
        self, key: TaskKey, head: StoredTaskRecord, bundle: ExecutionBundle
    ) -> RunnerOutcome:
        step = bundle.steps[-1]
        state: Literal["FAILED", "CANCELLED"] = "FAILED" if step.state == "FAILED" else "CANCELLED"
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "Closing a Run that cannot continue.")
        decision = RunDecision(
            state=state,
            decided_at=self._now(),
            end_reason="LIMIT_REACHED" if step.end_reason == "LIMIT_REACHED" else None,
        )
        await self._call(
            functools.partial(
                end_product_run,
                bundle.run.scope,
                decision,
                execution_store=self._execution,
                task_store=self._tasks,
            )
        )
        return await self._close(key, await self._head(key))

    async def _close(self, key: TaskKey, head: StoredTaskRecord) -> RunnerOutcome:
        if head.task.state == "WAITING_FOR_QUOTA":
            await self._set_task_state(head, "RUNNING", "Closing.")
        closure = await self._call(
            functools.partial(
                close_task_for_runner_kind,
                key,
                task_store=self._tasks,
                execution_store=self._execution,
                invocation_history=self._invocations,
                content_store=self._content,
            )
        )
        return RunnerOutcome(status="CLOSED", task_state=closure.task_state, closure=closure)

    async def _close_latest(self, key: TaskKey) -> RunnerOutcome:
        """Re-read the current Task head and close it while caller holds required admission."""
        return await self._close(key, await self._head(key))

    # ---- store helpers ------------------------------------------------------------------

    async def _project(
        self, scope: RunScope, attempt_id: str, decision: StepDecision
    ) -> ProductProjection:
        """Project an Attempt with a Step decision.

        A reconciled Attempt is no longer projected from a receipt: the projection accepts later
        Step decisions for it only through the stored reconciliation record (a replay of the
        same record with the new decision), so that is where they are routed.
        """
        stored = await self._bundle(scope)
        attempt = next(item for item in stored.bundle.attempts if item.attempt_id == attempt_id)
        if attempt.reconciliation is not None:
            return await self._call(
                functools.partial(
                    reconcile_product_attempt,
                    scope,
                    attempt_id,
                    attempt.reconciliation,
                    decision,
                    execution_store=self._execution,
                    invocation_history=self._invocations,
                    task_store=self._tasks,
                    live_actions=self._invocations,
                )
            )
        return await self._call(
            functools.partial(
                project_product_attempt,
                scope,
                attempt_id,
                decision,
                execution_store=self._execution,
                invocation_history=self._invocations,
                task_store=self._tasks,
                live_actions=self._invocations,
            )
        )

    async def _checkpoint(self, task_id: str, message: str) -> str:
        try:
            return await self._call(self._workspaces.checkpoint, task_id, message)
        except WorkspaceError as error:
            raise RunnerBlocked("the workspace checkpoint failed; a decision is needed") from error

    async def _checkpoint_head(self, task_id: str, message: str) -> str:
        await self._checkpoint(task_id, message)
        inspection = await self._call(self._workspaces.inspect, task_id)
        return str(inspection.head_commit)

    async def _model_turns(self, bundle: ExecutionBundle) -> int:
        turns = 0
        for attempt in bundle.attempts:
            invocation = await self._invocation(bundle.run.scope, attempt.attempt_id)
            if not is_not_started(invocation):
                turns += 1
        return turns

    async def _invocation(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None:
        return await self._call(self._invocations.get_invocation_for_attempt, scope, attempt_id)

    async def _head(self, key: TaskKey) -> StoredTaskRecord:
        if key.project_id != self._project_id:
            raise RunnerRefused("the Task belongs to another Project")
        head = await self._call(self._tasks.get_task, key)
        if head is None:
            raise RunnerRefused("the Task does not exist")
        if head.task.runner_kind != "PRODUCT":
            # The fixture projection and closure are never applied to this runner's Tasks, and
            # this runner never touches a fixture Task.
            raise RunnerRefused("the Task is not a PRODUCT Task")
        return head

    async def _bundle(self, scope: RunScope) -> StoredExecutionBundle:
        stored = await self._call(self._execution.get_run_bundle, scope)
        if stored is None:
            raise RunnerConflict("the Run has no execution bundle")
        return stored

    async def _revision(self, scope: RunScope) -> int:
        return (await self._bundle(scope)).storage_revision

    async def _write_bundle(
        self, scope: RunScope, expected: int | None, target: ExecutionBundle
    ) -> None:
        request = write_request(scope, expected, target)
        try:
            receipt = await self._call(self._execution.write_run_bundle, request)
        except ExecutionStoreConflict as error:
            raise RunnerConflict("the Run bundle write was rejected") from error
        validate_execution_write_receipt(request, receipt)

    async def _write_task(self, request: TaskWriteRequest) -> StoredTaskRecord:
        try:
            receipt = await self._call(self._tasks.write_task, request)
        except (TaskStoreConflict, TaskReferenceError) as error:
            raise RunnerConflict("the Task write was rejected") from error
        validate_task_write_receipt(request, receipt)
        return receipt.stored

    async def _set_task_state(
        self,
        head: StoredTaskRecord,
        state: Literal["RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"],
        reason: str,
        *,
        scope: RunScope | None = None,
    ) -> StoredTaskRecord:
        if head.task.state == state:
            return head
        data = head.task.model_dump(mode="python")
        data.update(state=state, updated_at=max(head.task.updated_at, self._now()))
        task = TaskRecord.model_validate(data)
        current_run = head.current_run if scope is None else scope
        request = TaskWriteRequest(
            write_id=self._digest_id(
                "tt",
                {
                    "key": head.key.model_dump(mode="json"),
                    "state": state,
                    "reason": reason,
                    "expected_revision": head.storage_revision,
                },
            ),
            task=task,
            current_run=current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason=reason,
            expected_revision=head.storage_revision,
            review=head.review,
        )
        stored = await self._write_task(request)
        if state != "WAITING_FOR_QUOTA":
            # The wait record is an index; a Task that is no longer waiting has no entry.
            await self._call(self._waits.remove, head.key.project_id, head.key.task_id)
            await self._call(
                self._observation_retries.remove, head.key.project_id, head.key.task_id
            )
        return stored

    async def _observation_retry(self, key: TaskKey) -> QuotaObservationRetry | None:
        try:
            return await self._call(self._observation_retries.get, key.project_id, key.task_id)
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise RunnerBlocked("quota observation retry schedule is unreadable") from error

    def _require_same_submission(
        self,
        head: StoredTaskRecord,
        goal: str,
        display_title: str | None,
        constraints: tuple[str, ...],
        criteria: tuple[str, ...],
        snapshot_id: str,
    ) -> None:
        task = head.task
        if (
            task.runner_kind != "PRODUCT"
            or task.goal != goal
            or task.display_title != display_title
            or task.constraints != constraints
            or task.acceptance_criteria != criteria
            or task.snapshot_id != snapshot_id
        ):
            raise RunnerRefused("the Task id exists with different inputs")

    def _role_revision(self, snapshot: ConfigurationSnapshot) -> int:
        role = next((item for item in snapshot.roles if item.role_id == self._role_id), None)
        if role is None or not any(
            item.role_id == role.role_id and item.role_revision == role.revision
            for item in snapshot.agents
        ):
            raise RunnerRefused("the snapshot pins no Agent of the runner Role")
        return role.revision

    def _require_declared_rules(
        self, bundle: ExecutionBundle, attempt: AttemptRecord, rules: tuple[ConfiningRule, ...]
    ) -> None:
        agent = next(item for item in bundle.snapshot.agents if item.agent_id == attempt.agent_id)
        role = next(item for item in bundle.snapshot.roles if item.role_id == agent.role_id)
        declared = {*agent.permission_ids, *role.permission_ids}
        if any(rule.rule_id not in declared for rule in rules):
            raise RunnerRefused("a confining rule is not declared in the Run's pinned snapshot")

    def _resolver(self, task_id: str) -> Callable[[str], Path]:
        reference = self._settings.task_workspace_ref

        def resolve(value: str) -> Path:
            if value != reference:
                raise RunnerRefused("unknown workspace reference")
            return self._workspaces.resolve(workspace_ref(task_id))

        return resolve

    # ---- plumbing -----------------------------------------------------------------------

    async def _call(self, function: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        worker = asyncio.create_task(
            asyncio.to_thread(functools.partial(function, *args, **kwargs))
        )
        deferred = _DEFERRED_CANCELLATION.get()
        if deferred is not None:
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError as error:
                    deferred.cancellation = error
                    current = asyncio.current_task()
                    if current is not None:
                        current.uncancel()
            return worker.result()
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            await _drain_offload(worker)
            raise

    async def _run_deferred_cancellation_phase(self, operation: Awaitable[T]) -> T:
        """Finish a bounded admitted phase in this task before propagating cancellation."""
        deferred = _DeferredCancellation()
        token = _DEFERRED_CANCELLATION.set(deferred)
        try:
            result = await operation
        finally:
            _DEFERRED_CANCELLATION.reset(token)
        if deferred.cancellation is not None:
            raise deferred.cancellation
        return result

    def _now(self) -> datetime:
        value = self._clock() if self._clock is not None else datetime.now(UTC)
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("clock must return an aware datetime")
        return value

    @staticmethod
    def _digest_id(prefix: str, payload: dict[str, Any]) -> str:
        encoded = json.dumps(
            {"encoding": _ENCODING, **payload},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode("ascii")
        digest = base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii")
        return f"{prefix}.{digest.rstrip('=').lower()}"

    @staticmethod
    def _validated_key(key: TaskKey) -> TaskKey:
        if not isinstance(key, TaskKey):
            raise RunnerRefused("key must be a TaskKey")
        try:
            return TaskKey.model_validate_json(key.model_dump_json())
        except (ValidationError, ValueError, TypeError) as error:
            raise RunnerRefused("Task key is invalid") from error

    @contextlib.contextmanager
    def _lock(self, key: TaskKey) -> Iterator[_ProductTaskLockCapability]:
        """Non-blocking kernel lock: the single writer of one Project/Task runner state."""
        key = self._validated_key(key)
        try:
            owner_task = asyncio.current_task()
        except RuntimeError:
            owner_task = None
        if owner_task is None:
            raise RunnerRefused("Task runner lock requires an active asyncio task")
        project_dir = self._lock_dir / key.project_id
        if self._existing_only_directories:
            _require_existing_private_directory(project_dir)
        else:
            project_dir.mkdir(mode=0o700, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        lock_path = project_dir / f"{key.task_id}.lock"
        try:
            descriptor = os.open(lock_path, flags, 0o600)
        except OSError as error:
            raise RunnerRefused("could not open the Task runner lock") from error
        anchor_descriptor = -1
        try:
            os.set_inheritable(descriptor, False)
            descriptor_identity = os.fstat(descriptor)
            if not stat.S_ISREG(descriptor_identity.st_mode):
                raise RunnerRefused("the Task runner lock is not a regular file")
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RunnerBusy("another runner call owns this Task") from error

            try:
                anchor_descriptor = os.dup(descriptor)
                os.set_inheritable(anchor_descriptor, False)
            except OSError as error:
                raise RunnerRefused("could not retain the Task runner lock descriptor") from error
            os.close(descriptor)
            descriptor = -1

            capability = object.__new__(_ProductTaskLockCapability)
            _PRODUCT_TASK_LOCK_CAPABILITIES[capability] = _ProductTaskLockState(
                key=key.model_copy(deep=True),
                owner_task=owner_task,
                descriptor=anchor_descriptor,
                lock_path=lock_path,
                device=descriptor_identity.st_dev,
                inode=descriptor_identity.st_ino,
            )
            try:
                capability.revalidate()
                yield capability
            finally:
                _PRODUCT_TASK_LOCK_CAPABILITIES.pop(capability, None)
        finally:
            if anchor_descriptor >= 0:
                try:
                    fcntl.flock(anchor_descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(anchor_descriptor)
            if descriptor >= 0:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                finally:
                    os.close(descriptor)


@dataclass(frozen=True, slots=True)
class _ProductTaskLockState:
    key: TaskKey
    owner_task: asyncio.Task[Any]
    descriptor: int
    lock_path: Path
    device: int
    inode: int


_PRODUCT_TASK_LOCK_CAPABILITIES: WeakKeyDictionary[
    _ProductTaskLockCapability, _ProductTaskLockState
] = WeakKeyDictionary()


def _exception_chain(error: BaseException) -> str:
    """Bounded `Type: message <- Type: message` text for a fail-closed boundary log."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(parts) < 4:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {str(current)[:200]}")
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)[:600]


def _product_task_lock_state(capability: _ProductTaskLockCapability) -> _ProductTaskLockState:
    state = _PRODUCT_TASK_LOCK_CAPABILITIES.get(capability)
    if state is None:
        raise RunnerRefused("Task lock capability is no longer held")
    return state


def _product_task_lock_require_owner(state: _ProductTaskLockState) -> None:
    try:
        current_task = asyncio.current_task()
    except RuntimeError:
        current_task = None
    if current_task is not state.owner_task:
        raise RunnerRefused("Task lock capability belongs to another asyncio task")


def _revalidate_product_task_lock(
    capability: _ProductTaskLockCapability, key: TaskKey | None
) -> None:
    state = _product_task_lock_state(capability)
    _product_task_lock_require_owner(state)
    if key is not None:
        if type(key) is not TaskKey:
            raise RunnerRefused("Task lock validation requires an exact TaskKey")
        if key != state.key:
            raise RunnerRefused("Task lock capability is bound to a different Task")
    try:
        fcntl.flock(state.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        raise RunnerRefused("the Task runner lock flock is no longer held") from error
    except OSError as error:
        raise RunnerRefused("the Task runner lock flock could not be revalidated") from error
    try:
        current_descriptor = os.fstat(state.descriptor)
        current_path = os.lstat(state.lock_path)
    except OSError as error:
        raise RunnerRefused("the Task runner lock identity is unavailable") from error
    identity = (state.device, state.inode)
    if (
        not stat.S_ISREG(current_descriptor.st_mode)
        or (current_descriptor.st_dev, current_descriptor.st_ino) != identity
    ):
        raise RunnerRefused("the Task runner lock descriptor identity changed")
    if (
        not stat.S_ISREG(current_path.st_mode)
        or (current_path.st_dev, current_path.st_ino) != identity
    ):
        raise RunnerRefused("the Task runner lock path identity changed")


class _ProductTaskLockCapability:
    """Opaque identity and revalidation view of one held Product Task flock."""

    __slots__ = ("__weakref__",)

    def __new__(cls, *_args: Any, **_kwargs: Any) -> _ProductTaskLockCapability:
        raise RunnerRefused("Task lock capabilities are issued only by ProductRunner._lock")

    @property
    def task_key(self) -> TaskKey:
        """Return the bound Project/Task identity while this context remains active."""
        state = _product_task_lock_state(self)
        _product_task_lock_require_owner(state)
        return state.key.model_copy(deep=True)

    def revalidate(self, key: TaskKey | None = None) -> None:
        """Revalidate task affinity and the retained lock witness's path binding."""
        _revalidate_product_task_lock(self, key)


def _require_existing_private_directory(path: Path) -> None:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise RunnerRefused("a required Product Runtime directory is unavailable") from error
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise RunnerRefused("a required Product Runtime directory is unsafe")


async def _drain_offload(worker: asyncio.Task[Any]) -> None:
    """Keep the caller's Task lock until a started store/workspace thread has settled."""
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break
    if worker.done() and not worker.cancelled():
        try:
            worker.exception()
        except asyncio.CancelledError:
            pass


__all__ = ["ProductRunner"]
