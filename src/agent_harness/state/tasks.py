"""Portable current-Task journal contracts and lifecycle validation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    AfterValidator,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    ValidationError,
    model_serializer,
    model_validator,
)

from agent_harness.contracts import ArtifactReference, ExecutionBundle, RunScope, TaskRecord
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, OpaqueId
from agent_harness.contracts.execution import (
    AttemptReconciliation,
    AttemptRecord,
    GitCommitId,
    RunnerKind,
    TaskState,
)
from agent_harness.state.interfaces import StorageError
from agent_harness.state.invocations import (
    LiveActionEntry,
    ProviderInvocationRecord,
    validate_response_actions,
)

_DIGEST = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
_MIN_SIGNED_64 = -(2**63)
_MAX_SIGNED_64 = 2**63 - 1
_MAX_TASK_PAGE_SIZE = 128


def _nonblank_reason(value: str) -> str:
    if not value.strip():
        raise ValueError("reason must not be blank")
    return value


ReasonText = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=1024),
    AfterValidator(_nonblank_reason),
]


class TaskKey(ContractModel):
    """Explicit Project/Task identity for current authority and receipt history."""

    project_id: OpaqueId
    task_id: OpaqueId


class TaskClosureEvaluation(ContractModel):
    """Claimed evaluation facts bound to one published, byte-verified report."""

    report_ref: ArtifactReference
    report_sha256: _DIGEST
    plan_sha256: _DIGEST
    outcome: Literal["PASSED", "FAILED"]


class ProductAttemptEvidence(ContractModel):
    """How one terminal Attempt of a PRODUCT Run is justified at closure.

    RECEIPT: its own settled retained receipt (fingerprint required). RECONCILED: a recorded
    reconciliation decision; the fingerprint pins a retained receipt when the invocation has one.
    """

    attempt_id: OpaqueId
    basis: Literal["RECEIPT", "RECONCILED"]
    invocation_fingerprint: _DIGEST | None = None

    @model_validator(mode="after")
    def validate_basis(self) -> ProductAttemptEvidence:
        if self.basis == "RECEIPT" and self.invocation_fingerprint is None:
            raise ValueError("receipt-settled Attempt evidence requires a receipt fingerprint")
        return self


class ProductClosureEvidence(ContractModel):
    """Per-Attempt closure facts of a multi-Step, multi-Attempt PRODUCT Run, in bundle order."""

    attempts: tuple[ProductAttemptEvidence, ...] = ()


class TaskClosureEvidence(ContractModel):
    """Pinned immutable facts that justify a terminal Task after Run attachment.

    Fixture form: `attempt_id` and `invocation_fingerprint` name the one Attempt. PRODUCT form:
    `product` lists every Attempt and the two fixture fields are absent. Absent fields are
    omitted from serialization, so fixture evidence JSON and digests are unchanged.
    """

    run_storage_revision: int = Field(strict=True, gt=0)
    run_state: Literal["COMPLETED", "FAILED", "CANCELLED"]
    attempt_id: OpaqueId | None = None
    invocation_fingerprint: _DIGEST | None = None
    evaluation: TaskClosureEvaluation | None = None
    product: ProductClosureEvidence | None = None

    @model_serializer(mode="wrap")
    def _omit_absent_fields(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        for name in ("attempt_id", "invocation_fingerprint", "product"):
            if data.get(name) is None:
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def validate_form(self) -> TaskClosureEvidence:
        fixture_form = self.attempt_id is not None and self.invocation_fingerprint is not None
        absent = self.attempt_id is None and self.invocation_fingerprint is None
        if self.product is None and not fixture_form:
            raise ValueError("fixture closure evidence requires an Attempt and a fingerprint")
        if self.product is not None and not absent:
            raise ValueError("PRODUCT closure evidence carries no single Attempt fields")
        return self


class TaskReviewDecision(ContractModel):
    """The user's stored review decision on a PRODUCT Task: written before RUNNING resumes.

    While present, no dispatch is permitted: a restart that finds it closes the Task from the
    decision and never calls a provider.
    """

    decision: Literal["APPROVED", "REJECTED"]
    actor_id: OpaqueId
    decided_at: AwareUtcTimestamp
    result_artifact: ArtifactReference
    result_artifact_sha256: _DIGEST
    head_commit_id: GitCommitId
    dispatch_forbidden: Literal[True] = True


class StoredTaskRecord(ContractModel):
    """Current Task facts at one immutable journal revision."""

    storage_revision: int = Field(strict=True, gt=0)
    task: TaskRecord
    current_run: RunScope | None = None
    evaluation_plan_sha256: _DIGEST | None = None
    closure: TaskClosureEvidence | None = None
    review: TaskReviewDecision | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_closure(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.closure is None:
            data.pop("closure", None)
        if self.review is None:
            data.pop("review", None)
        return data

    @property
    def key(self) -> TaskKey:
        return TaskKey(project_id=self.task.project_id, task_id=self.task.task_id)


class TaskWriteRequest(ContractModel):
    """Compare-and-swap Task transition with a caller-sanitized reason."""

    write_id: OpaqueId
    task: TaskRecord
    current_run: RunScope | None = None
    evaluation_plan_sha256: _DIGEST | None = None
    closure: TaskClosureEvidence | None = None
    reason: ReasonText
    expected_revision: int | None = Field(default=None, strict=True, gt=0)
    review: TaskReviewDecision | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_closure(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.closure is None:
            data.pop("closure", None)
        if self.review is None:
            data.pop("review", None)
        return data


class TaskWriteReceipt(ContractModel):
    """Original immutable Task decision and its commit timestamp."""

    write_id: OpaqueId
    stored: StoredTaskRecord
    reason: ReasonText
    committed_at: AwareUtcTimestamp


class TaskPageCursor(ContractModel):
    """Project-scoped keyset position for bounded current-Task discovery."""

    project_id: OpaqueId
    created_at_us: int = Field(strict=True, ge=_MIN_SIGNED_64, le=_MAX_SIGNED_64)
    task_id: OpaqueId


class TaskPage(ContractModel):
    """One internally consistent page of current Task heads."""

    items: tuple[StoredTaskRecord, ...] = Field(max_length=_MAX_TASK_PAGE_SIZE)
    next_cursor: TaskPageCursor | None = None

    @model_validator(mode="after")
    def validate_page(self) -> TaskPage:
        if not self.items:
            if self.next_cursor is not None:
                raise ValueError("an empty Task page cannot have a cursor")
            return self
        project_ids = {item.task.project_id for item in self.items}
        if len(project_ids) != 1:
            raise ValueError("Task page items must belong to one Project")
        task_ids = tuple(item.task.task_id for item in self.items)
        if len(task_ids) != len(set(task_ids)):
            raise ValueError("Task page items must not contain duplicate Tasks")
        keys = tuple(
            (_task_created_at_us(item.task.created_at), item.task.task_id) for item in self.items
        )
        if keys != tuple(sorted(set(keys))):
            raise ValueError("Task page items must be strictly ordered")
        if self.next_cursor is not None:
            last_created_at, last_task_id = keys[-1]
            if (
                self.next_cursor.project_id != next(iter(project_ids))
                or self.next_cursor.created_at_us != last_created_at
                or self.next_cursor.task_id != last_task_id
            ):
                raise ValueError("Task page cursor must match its last item")
        return self


class TaskHeadSummary(ContractModel):
    """Current Task identity and lifecycle fields for discovery."""

    key: TaskKey
    runner_kind: RunnerKind
    state: TaskState


class TaskHeadPage(ContractModel):
    """One bounded page of Task summaries for discovery."""

    items: tuple[TaskHeadSummary, ...] = Field(max_length=_MAX_TASK_PAGE_SIZE)
    next_cursor: TaskPageCursor | None = None


class TaskStoreMigrationReceipt(ContractModel):
    """Bounded result summary for an explicit TaskStore format migration."""

    source_version: Literal[1]
    target_version: Literal[2]
    migrated_task_count: int = Field(strict=True, ge=0, le=_MAX_SIGNED_64)
    migrated_write_receipt_count: int = Field(strict=True, ge=0, le=_MAX_SIGNED_64)


class TaskStoreConflict(StorageError):
    """A Task identity, compare-and-swap value, or lifecycle transition conflicts."""


class TaskReferenceError(StorageError):
    """A new Task write refers to missing or mismatched stored history."""


class TaskClosurePortsMissing(StorageError):
    """A Task chain holds closure evidence but a required history port was not supplied."""


class TaskStore(Protocol):
    """Synchronous authoritative current-Task and immutable-receipt boundary."""

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None: ...

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None: ...

    def list_project_tasks(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskPage: ...

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt: ...


def _task_created_at_us(value: datetime) -> int:
    """Convert an aware timestamp to exact signed UTC epoch microseconds."""
    delta = value.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)
    created_at_us = delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds
    if not _MIN_SIGNED_64 <= created_at_us <= _MAX_SIGNED_64:
        raise ValueError("Task creation timestamp is outside the signed 64-bit range")
    return created_at_us


def validate_task_write_receipt(request: TaskWriteRequest, receipt: TaskWriteReceipt) -> None:
    """Raise ValueError unless a stored receipt exactly represents its request."""
    if not isinstance(request, TaskWriteRequest) or not isinstance(receipt, TaskWriteReceipt):
        raise TypeError("request and receipt must use Task journal models")
    try:
        request = TaskWriteRequest.model_validate_json(request.model_dump_json())
        receipt = TaskWriteReceipt.model_validate_json(receipt.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("Task write request or receipt is invalid") from error
    expected_revision = 1 if request.expected_revision is None else request.expected_revision + 1
    expected = StoredTaskRecord(
        storage_revision=expected_revision,
        task=request.task,
        current_run=request.current_run,
        evaluation_plan_sha256=request.evaluation_plan_sha256,
        closure=request.closure,
        review=request.review,
    )
    if receipt.write_id != request.write_id:
        raise ValueError("receipt write_id does not match the request")
    if receipt.reason != request.reason:
        raise ValueError("receipt reason does not match the request")
    if receipt.stored != expected:
        raise ValueError("receipt stored Task does not match the request")


def immutable_task_inputs(task: TaskRecord) -> tuple[object, ...]:
    """Return the fields fixed for the lifetime of a Task journal identity."""
    return (
        task.project_id,
        task.task_id,
        task.snapshot_id,
        task.created_at,
        task.goal,
        task.display_title,
        task.constraints,
        task.acceptance_criteria,
        task.runner_kind,
    )


def task_references(task: TaskRecord) -> tuple[ArtifactReference, ...]:
    return (*task.result_artifact_refs, *task.validation_artifact_refs)


def reference_key(reference: ArtifactReference) -> tuple[str, str, str, str]:
    return (
        reference.scope.project_id,
        reference.scope.task_id,
        reference.scope.run_id,
        reference.artifact_id,
    )


_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
RUN_STATE_ATTEMPT_OUTCOME: Mapping[str, str] = MappingProxyType(
    {
        "COMPLETED": "SUCCEEDED",
        "FAILED": "FAILED",
        "CANCELLED": "CANCELLED",
    }
)


def validate_closure_outcome(state: TaskState, closure: TaskClosureEvidence) -> None:
    """Raise TaskStoreConflict unless the Task state follows the closure outcome table."""
    evaluation = closure.evaluation
    if state == "COMPLETED":
        allowed = (
            closure.run_state == "COMPLETED"
            and evaluation is not None
            and evaluation.outcome == "PASSED"
        )
    elif state == "FAILED":
        allowed = (closure.run_state == "FAILED" and evaluation is None) or (
            closure.run_state == "COMPLETED"
            and evaluation is not None
            and evaluation.outcome == "FAILED"
        )
    elif state == "CANCELLED":
        allowed = closure.run_state == "CANCELLED" and evaluation is None
    else:
        allowed = False
    if not allowed:
        raise TaskStoreConflict("Task state does not follow from the closure evidence")


def validate_task_shape(
    task: TaskRecord,
    current_run: RunScope | None,
    *,
    initial: bool,
    closure: TaskClosureEvidence | None = None,
    evaluation_plan_sha256: str | None = None,
    review: TaskReviewDecision | None = None,
) -> None:
    """Validate lifecycle shape independent of supplied history ports."""
    if current_run is not None and (
        current_run.project_id != task.project_id or current_run.task_id != task.task_id
    ):
        raise TaskStoreConflict("selected Run must belong to this Project and Task")
    if review is not None:
        if task.runner_kind != "PRODUCT":
            raise TaskStoreConflict("only a PRODUCT Task carries a review decision")
        if current_run is None:
            raise TaskStoreConflict("a review decision requires a selected Run")
        if review.result_artifact not in task.result_artifact_refs:
            raise TaskStoreConflict("the reviewed result is not a declared Task result")
    if closure is not None:
        if (closure.product is not None) != (task.runner_kind == "PRODUCT"):
            raise TaskStoreConflict("closure evidence form does not match the Task runner kind")
        if task.runner_kind == "PRODUCT" and (closure.evaluation is not None) != (
            review is not None
        ):
            raise TaskStoreConflict("PRODUCT closure evaluation and review decision go together")
    if task.state in _TERMINAL_STATES:
        if current_run is None:
            if task.state == "COMPLETED":
                raise TaskStoreConflict("COMPLETED requires a selected Run and closure evidence")
            if task.result_artifact_refs or task.validation_artifact_refs:
                raise TaskStoreConflict("terminal Task writes require an unattached Run-free Task")
            if closure is not None:
                raise TaskStoreConflict("closure evidence requires a selected Run")
        else:
            if closure is None:
                raise TaskStoreConflict("terminal Task writes after Run attachment need closure")
            validate_closure_outcome(task.state, closure)
            if task.finished_at != task.updated_at:
                raise TaskStoreConflict("closing Task finished_at must equal updated_at")
            if closure.evaluation is not None:
                if evaluation_plan_sha256 != closure.evaluation.plan_sha256:
                    raise TaskStoreConflict("closure plan does not match the Task evaluation pin")
                if closure.evaluation.report_ref not in task.validation_artifact_refs:
                    raise TaskStoreConflict("closure report is not a validation reference")
    else:
        if closure is not None:
            raise TaskStoreConflict("closure evidence is only valid on a terminal Task")
        if task.state == "PENDING":
            if current_run is not None:
                raise TaskStoreConflict("PENDING Tasks cannot select a Run")
            if task.result_artifact_refs or task.validation_artifact_refs:
                raise TaskStoreConflict("PENDING Tasks cannot contain artifact references")
        elif current_run is None:
            raise TaskStoreConflict("started Tasks require a selected Run")

    if initial and (
        task.state != "PENDING"
        or current_run is not None
        or task.result_artifact_refs
        or task.validation_artifact_refs
        or task.finished_at is not None
    ):
        raise TaskStoreConflict("initial Task revision must be a clean PENDING creation")


def validate_reference_categories(task: TaskRecord) -> None:
    """Require exact Project/Task lineage and per-category uniqueness."""
    for references, label in (
        (task.result_artifact_refs, "result"),
        (task.validation_artifact_refs, "validation"),
    ):
        keys = tuple(reference_key(reference) for reference in references)
        if len(keys) != len(set(keys)):
            raise TaskStoreConflict(f"Task {label} references contain duplicates")
        if any(
            reference.scope.project_id != task.project_id or reference.scope.task_id != task.task_id
            for reference in references
        ):
            raise TaskReferenceError("Task artifact reference has a different Project or Task")


def validate_reference_append(previous: TaskRecord, current: TaskRecord) -> None:
    for old_refs, new_refs, label in (
        (previous.result_artifact_refs, current.result_artifact_refs, "result"),
        (previous.validation_artifact_refs, current.validation_artifact_refs, "validation"),
    ):
        if len(new_refs) < len(old_refs) or new_refs[: len(old_refs)] != old_refs:
            raise TaskStoreConflict(f"Task cannot remove or rewrite {label} references")


_ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    "PENDING": frozenset({"RUNNING", "FAILED", "CANCELLED"}),
    "RUNNING": frozenset(
        {
            "WAITING_FOR_QUOTA",
            "WAITING_FOR_APPROVAL",
            "RECOVERING",
            "COMPLETED",
            "FAILED",
            "CANCELLED",
        }
    ),
    "WAITING_FOR_QUOTA": frozenset({"RUNNING", "RECOVERING"}),
    "WAITING_FOR_APPROVAL": frozenset({"RUNNING", "RECOVERING"}),
    "RECOVERING": frozenset(
        {"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "COMPLETED", "FAILED", "CANCELLED"}
    ),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
    "COMPLETED": frozenset(),
}


def validate_task_transition(previous: StoredTaskRecord, request: TaskWriteRequest) -> None:
    """Validate allowed current Task progression and retained immutable facts."""
    old_task = previous.task
    task = request.task
    if immutable_task_inputs(old_task) != immutable_task_inputs(task):
        raise TaskStoreConflict("Task immutable inputs cannot change")
    if previous.evaluation_plan_sha256 != request.evaluation_plan_sha256:
        raise TaskStoreConflict("Task evaluation policy pin cannot change")
    review_added = previous.review is None and request.review is not None
    if previous.review is not None:
        if request.review != previous.review:
            raise TaskStoreConflict("a recorded review decision cannot change or be removed")
    elif review_added and not (
        old_task.state == "WAITING_FOR_APPROVAL" and request.task.state == "WAITING_FOR_APPROVAL"
    ):
        raise TaskStoreConflict("a review decision is recorded by a WAITING_FOR_APPROVAL write")
    if previous.current_run is not None:
        if request.current_run != previous.current_run:
            raise TaskStoreConflict("selected Task Run cannot change")
    elif old_task.state != "PENDING":
        raise TaskStoreConflict("non-PENDING Task requires its selected Run")

    allowed = _ALLOWED_TRANSITIONS[old_task.state]
    same_state_append = task.state == old_task.state and task.state not in {
        "PENDING",
        "FAILED",
        "CANCELLED",
        "COMPLETED",
    }
    if task.state == old_task.state and not same_state_append:
        raise TaskStoreConflict("same-state Task write is unsupported")
    if task.state != old_task.state and task.state not in allowed:
        raise TaskStoreConflict("Task lifecycle transition is unsupported")
    if old_task.state in {"FAILED", "CANCELLED", "COMPLETED"}:
        raise TaskStoreConflict("terminal Task state is immutable")
    if task.updated_at < old_task.updated_at:
        raise TaskStoreConflict("Task updated_at cannot move backward")
    if task.finished_at is not None and task.finished_at < old_task.updated_at:
        raise TaskStoreConflict("terminal Task finish cannot precede its previous update")
    validate_reference_categories(task)
    validate_reference_append(old_task, task)
    references_added = (
        task.result_artifact_refs != old_task.result_artifact_refs
        or task.validation_artifact_refs != old_task.validation_artifact_refs
    )
    if same_state_append and not references_added and not review_added:
        raise TaskStoreConflict("same-state Task writes must append artifact references")
    if task.state in _TERMINAL_STATES and old_task.state != "PENDING" and references_added:
        raise TaskStoreConflict("a closing Task write cannot change artifact references")
    if (
        task.state in {"FAILED", "CANCELLED"}
        and old_task.state == "PENDING"
        and (
            request.current_run is not None
            or task.result_artifact_refs
            or task.validation_artifact_refs
        )
    ):
        raise TaskStoreConflict("pre-start terminal Task writes cannot hold a Run or references")


class ProductRunViolation(ValueError):
    """A PRODUCT Run does not satisfy the closure rules; the message names the rule."""


_KNOWN_ATTEMPT_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_SETTLED_ACTION_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_MEDIATED_TOOL_OPERATION_PREFIX = "harness.tool.v1."
InvocationLookup = Callable[[RunScope, str], ProviderInvocationRecord | None]
LiveEntriesLookup = Callable[[RunScope, str], tuple[LiveActionEntry, ...]]


def unknown_outcome_action_ids(
    invocation: ProviderInvocationRecord, entries: tuple[LiveActionEntry, ...]
) -> frozenset[str]:
    """Authorized actions of an invocation whose outcome the retained receipt does not settle.

    Counts every journaled live ALLOW decision, every mediated Harness tool intent (its local
    authorization is stored separately), and every planned action, minus the actions the receipt
    records as SUCCEEDED, FAILED or CANCELLED. A mediated intent remains potentially authorized
    until a settled ActionRecord appears. Raises ValueError when journal rows are invalid.
    """
    plan = invocation.plan
    validate_response_actions(plan, (), entries)
    authorized = {item.action_id for item in plan.actions}
    authorized |= {
        item.intent.action_id
        for item in entries
        if item.kind == "DECISION" and item.decision is not None and item.decision.allowed
    }
    authorized |= {
        item.intent.action_id
        for item in entries
        if item.kind == "INTENT"
        and item.intent.operation.startswith(_MEDIATED_TOOL_OPERATION_PREFIX)
        and item.intent.operation[len(_MEDIATED_TOOL_OPERATION_PREFIX) :]
    }
    receipt = invocation.receipt
    settled = (
        set()
        if receipt is None
        else {
            item.intent.action_id
            for item in receipt.response.actions
            if item.outcome in _SETTLED_ACTION_OUTCOMES
        }
    )
    return frozenset(authorized - settled)


def receipt_is_settled(invocation: ProviderInvocationRecord) -> bool:
    """Report whether a retained receipt is a settled known outcome (pure, no store access).

    True only when the invocation retains a receipt whose result outcome is SUCCEEDED, FAILED or
    CANCELLED, whose process terminated, whose effects are known, whose response actions are all
    settled and whose PARTIAL effects are backed by a SUCCEEDED action: the M1-04i settlement
    rules, restated here so the journal and the product projection share one definition.
    """
    receipt = invocation.receipt
    if receipt is None:
        return False
    result = receipt.response.exchange.result
    actions = receipt.response.actions
    if result is None or result.outcome not in _KNOWN_ATTEMPT_OUTCOMES:
        return False
    if result.process_terminated is not True or result.effects == "UNKNOWN":
        return False
    if any(item.outcome not in _SETTLED_ACTION_OUTCOMES for item in actions):
        return False
    return not (
        result.effects == "PARTIAL" and not any(item.outcome == "SUCCEEDED" for item in actions)
    )


def derive_product_attempt_evidence(
    bundle: ExecutionBundle,
    invocation_for: InvocationLookup,
    live_entries_for: LiveEntriesLookup | None = None,
) -> tuple[ProductAttemptEvidence, ...]:
    """Check the PRODUCT closure rules on a terminal Run bundle and return the Attempt evidence.

    Raises ProductRunViolation unless: the Run is terminal; every Step and Attempt is terminal;
    the Run state equals the last Step's state (a Run without Steps is FAILED or CANCELLED);
    Steps and Attempts are in creation order; every Attempt is settled by its own retained
    receipt (outcome, times and effects) or carries a reconciliation record over an invocation
    that was dispatched and has no settled receipt (a RUNNER record also needs every authorized
    action with an unknown outcome confined by a named rule, checked against the journal rows
    given by `live_entries_for`); and a COMPLETED Run's final Attempt (the
    highest number of the last Step) is SUCCEEDED and settled by its receipt, never reconciled.
    Run-level fields such as checkpoint_ref are not used. Artifact declaration is a separate rule.
    """
    if bundle.task.runner_kind != "PRODUCT":
        raise ProductRunViolation("the Run does not belong to a PRODUCT Task")
    run = bundle.run
    if run.state not in _TERMINAL_STATES or run.finished_at is None:
        raise ProductRunViolation("the Run is not terminal")
    steps = bundle.steps
    if not steps:
        if run.state == "COMPLETED":
            raise ProductRunViolation("a COMPLETED Run needs a Step")
    else:
        if any(step.state not in _TERMINAL_STATES for step in steps):
            raise ProductRunViolation("a Step is not terminal")
        if any(later.created_at < earlier.created_at for earlier, later in zip(steps, steps[1:])):
            raise ProductRunViolation("Steps are not in creation order")
        if steps[-1].state != run.state:
            raise ProductRunViolation("the Run state differs from the last Step state")
    attempts = bundle.attempts
    if any(later.created_at < earlier.created_at for earlier, later in zip(attempts, attempts[1:])):
        raise ProductRunViolation("Attempts are not in creation order")
    evidence: list[ProductAttemptEvidence] = []
    for attempt in attempts:
        if attempt.outcome not in _KNOWN_ATTEMPT_OUTCOMES:
            raise ProductRunViolation("an Attempt is not terminal")
        evidence.append(_attempt_evidence(run.scope, attempt, invocation_for, live_entries_for))
    if run.state == "COMPLETED":
        last_step = steps[-1]
        own = [item for item in attempts if item.step_id == last_step.step_id]
        if not own:
            raise ProductRunViolation("a COMPLETED Run needs a final Attempt")
        final = max(own, key=lambda item: item.attempt_number)
        if final.outcome != "SUCCEEDED" or final.reconciliation is not None:
            raise ProductRunViolation("a COMPLETED Run needs a settled SUCCEEDED final Attempt")
    return tuple(evidence)


def _check_confinement(
    attempt: AttemptRecord,
    record: AttemptReconciliation,
    invocation: ProviderInvocationRecord,
    live_entries_for: LiveEntriesLookup | None,
) -> None:
    """A RUNNER record confines every unknown-outcome authorized action; a rule names only one."""
    entries: tuple[LiveActionEntry, ...] = ()
    if invocation.plan.live_actions != "NONE":
        if live_entries_for is None:
            raise ProductRunViolation("the live-action journal is not available")
        entries = live_entries_for(invocation.plan.request.scope, attempt.attempt_id)
    try:
        unknown = unknown_outcome_action_ids(invocation, entries)
    except ValueError as error:
        raise ProductRunViolation("the live-action journal is invalid") from error
    confined = {rule.action_id for rule in record.confining_rules}
    if not confined <= unknown:
        raise ProductRunViolation("a confining rule names an action without an unknown outcome")
    if record.actor_kind == "RUNNER" and not unknown <= confined:
        raise ProductRunViolation("a RUNNER reconciliation leaves an unknown outcome unconfined")


def _attempt_evidence(
    scope: RunScope,
    attempt: AttemptRecord,
    invocation_for: InvocationLookup,
    live_entries_for: LiveEntriesLookup | None,
) -> ProductAttemptEvidence:
    invocation = invocation_for(scope, attempt.attempt_id)
    if invocation is None:
        raise ProductRunViolation("an Attempt has no retained invocation")
    if (
        not isinstance(invocation, ProviderInvocationRecord)
        or invocation.plan.request.scope != scope
        or invocation.plan.request.attempt_id != attempt.attempt_id
    ):
        raise ProductRunViolation("a retained invocation does not match its Attempt")
    if attempt.reconciliation is not None:
        if invocation.phase == "PLANNED":
            raise ProductRunViolation("a reconciled Attempt was never dispatched")
        if receipt_is_settled(invocation):
            raise ProductRunViolation("a reconciliation cannot override a settled receipt")
        _check_confinement(attempt, attempt.reconciliation, invocation, live_entries_for)
        receipt = invocation.receipt
        return ProductAttemptEvidence(
            attempt_id=attempt.attempt_id,
            basis="RECONCILED",
            invocation_fingerprint=None if receipt is None else receipt.fingerprint,
        )
    receipt = invocation.receipt
    if invocation.phase != "RECEIVED" or receipt is None or not receipt_is_settled(invocation):
        raise ProductRunViolation("an Attempt is not settled by its own receipt")
    result = receipt.response.exchange.result
    assert result is not None
    if (
        result.outcome != attempt.outcome
        or result.started_at != attempt.started_at
        or result.finished_at != attempt.finished_at
    ):
        raise ProductRunViolation("an Attempt does not match its settled receipt")
    return ProductAttemptEvidence(
        attempt_id=attempt.attempt_id,
        basis="RECEIPT",
        invocation_fingerprint=receipt.fingerprint,
    )


__all__ = [
    "InvocationLookup",
    "LiveEntriesLookup",
    "ProductAttemptEvidence",
    "ProductClosureEvidence",
    "ProductRunViolation",
    "RUN_STATE_ATTEMPT_OUTCOME",
    "TaskReviewDecision",
    "derive_product_attempt_evidence",
    "receipt_is_settled",
    "unknown_outcome_action_ids",
    "StoredTaskRecord",
    "TaskClosureEvaluation",
    "TaskClosureEvidence",
    "TaskClosurePortsMissing",
    "TaskHeadPage",
    "TaskHeadSummary",
    "TaskKey",
    "TaskPage",
    "TaskPageCursor",
    "TaskReferenceError",
    "TaskStore",
    "TaskStoreConflict",
    "TaskStoreMigrationReceipt",
    "TaskWriteReceipt",
    "TaskWriteRequest",
    "immutable_task_inputs",
    "reference_key",
    "task_references",
    "validate_closure_outcome",
    "validate_reference_append",
    "validate_reference_categories",
    "validate_task_shape",
    "validate_task_transition",
    "validate_task_write_receipt",
]
