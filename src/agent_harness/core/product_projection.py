"""Per-Attempt projection, runner decisions, reconciliation and Run end of a PRODUCT Run.

Separate from the fixture-only `run_projection`, which stays one-Attempt and first-receipt
terminal. Every write is one compare-and-swap Run bundle write, checked twice (the M1-04h F1 rule:
the last check runs on the exact head that becomes the CAS base). No clock is read: every
timestamp comes from retained facts or from the explicit decision the runner supplies.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator

from agent_harness.contracts import (
    ActionRecord,
    ArtifactReference,
    AttemptRecord,
    ExecutionBundle,
    ProviderExecutionResult,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.contracts.common import AwareUtcTimestamp, ContractModel, NonBlankText, OpaqueId
from agent_harness.contracts.execution import (
    AttemptOutcome,
    AttemptReconciliation,
    StepEndReason,
    TaskState,
)
from agent_harness.state import (
    ExecutionStore,
    ExecutionStoreConflict,
    ExecutionWriteRequest,
    StorageCorruptionError,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
    TaskStoreConflict,
    TaskWriteRequest,
    validate_execution_write_receipt,
    validate_task_write_receipt,
)
from agent_harness.state.invocations import (
    LiveActionEntry,
    LiveActionHistory,
    ProviderInvocationHistory,
    ProviderInvocationPlan,
    ProviderInvocationRecord,
    validate_response_actions,
)
from agent_harness.state.tasks import receipt_is_settled, unknown_outcome_action_ids

ProductProjectionStatus = Literal[
    "PROJECTED",
    "ALREADY_PROJECTED",
    "UNKNOWN",
    "RECONCILED",
    "ALREADY_RECONCILED",
    "RUN_ENDED",
    "ALREADY_ENDED",
]

_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_OPEN_TASK_STATES = frozenset(
    {"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"}
)
_RECOVERABLE_TASK_STATES = frozenset({"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL"})
_KNOWN_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_STEP_STATE_FOR_OUTCOME: dict[str, TaskState] = {
    "SUCCEEDED": "COMPLETED",
    "FAILED": "FAILED",
    "CANCELLED": "CANCELLED",
}
_SETTLED_ACTION_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_ENCODING = "agent-harness-product-projection-v1"
_RECOVERING_REASON = "Attempt outcome unknown; Task recovering."


class ProductProjectionError(Exception):
    """Base class for portable PRODUCT Run projection failures."""


class ProductProjectionIneligible(ProductProjectionError):
    """The current stored state or request does not permit the write; nothing was written."""


class ProductProjectionInconsistentEvidence(ProductProjectionError):
    """Retained evidence contradicts the stored Run or itself; nothing was written."""


class ProductProjectionConflict(ProductProjectionError):
    """A compare-and-swap was lost or history conflicts; the store error is chained."""


class StepDecision(ContractModel):
    """The runner's explicit decision about the Step of a projected Attempt.

    CONTINUE keeps the Step open (a retry may follow). END ends it in the state of the Attempt
    outcome (COMPLETED, FAILED or CANCELLED), optionally with a reason on FAILED. CANCEL ends it
    CANCELLED after any known Attempt outcome (a user cancellation, for instance while a review
    waits or after a reconciliation). SWITCH ends the
    Step FAILED with reason QUOTA after a FAILED Attempt and opens a PENDING Step, at
    `decided_at`, for another Agent of the same Role.
    """

    kind: Literal["CONTINUE", "END", "SWITCH", "CANCEL"]
    end_reason: StepEndReason | None = None
    decided_at: AwareUtcTimestamp | None = None
    next_step_id: OpaqueId | None = None
    next_agent_id: OpaqueId | None = None
    next_description: NonBlankText | None = None

    @model_validator(mode="after")
    def validate_kind(self) -> StepDecision:
        switch_fields = (
            self.decided_at,
            self.next_step_id,
            self.next_agent_id,
            self.next_description,
        )
        if self.kind == "SWITCH":
            if any(item is None for item in switch_fields):
                raise ValueError("a SWITCH decision names the next Step, Agent and time")
            if self.end_reason is not None:
                raise ValueError("a SWITCH decision ends the Step with the QUOTA reason itself")
        else:
            if any(item is not None for item in switch_fields):
                raise ValueError("only a SWITCH decision opens a Step")
            if self.kind in {"CONTINUE", "CANCEL"} and self.end_reason is not None:
                raise ValueError("only an END decision carries an end_reason")
        return self


class RunDecision(ContractModel):
    """The runner's explicit decision that ends the Run in the state of its last Step."""

    state: Literal["COMPLETED", "FAILED", "CANCELLED"]
    decided_at: AwareUtcTimestamp
    end_reason: StepEndReason | None = None

    @model_validator(mode="after")
    def validate_reason(self) -> RunDecision:
        if self.end_reason is not None and self.state != "FAILED":
            raise ValueError("a Run end_reason requires the FAILED state")
        return self


class ProductProjection(ContractModel):
    """Observation of one PRODUCT projection write or fixed point, not Task acceptance."""

    scope: RunScope
    attempt_id: OpaqueId | None = None
    status: ProductProjectionStatus
    attempt_outcome: AttemptOutcome | None = None
    step_state: TaskState | None = None
    run_state: TaskState
    run_storage_revision: int = Field(strict=True, gt=0)
    receipt_fingerprint: str | None = None
    task_state: TaskState | None = None


@dataclass(frozen=True)
class _Ports:
    execution_store: ExecutionStore
    invocation_history: ProviderInvocationHistory | None
    task_store: TaskStore
    live_actions: LiveActionHistory | None


@dataclass(frozen=True)
class _Plan:
    request: ExecutionWriteRequest
    status: ProductProjectionStatus
    attempt_id: str | None
    fingerprint: str | None


@dataclass(frozen=True)
class _Loaded:
    stored: StoredExecutionBundle
    attempt: AttemptRecord
    invocation: ProviderInvocationRecord
    live_entries: tuple[LiveActionEntry, ...]


def project_product_attempt(
    scope: RunScope,
    attempt_id: str,
    decision: StepDecision,
    *,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    task_store: TaskStore,
    live_actions: LiveActionHistory | None = None,
) -> ProductProjection:
    """Project one Attempt of a PRODUCT Run from its retained receipt, with a Step decision.

    A settled receipt makes the Attempt SUCCEEDED, FAILED or CANCELLED. An unsettled receipt (or
    a DISPATCHED invocation without one) makes it UNKNOWN and then moves the Task to
    RECOVERING (a second, idempotent write after the Run bundle write); such an Attempt is
    resolved only by `reconcile_product_attempt`. The Step and Run never become terminal from
    the receipt alone: only `decision` ends or switches the Step, and `end_product_run` ends
    the Run. Run-level fields such as checkpoint_ref are not consulted.
    """
    valid_scope = _validate_scope(scope)
    valid_decision = _validate_model(decision, StepDecision)
    ports = _Ports(execution_store, invocation_history, task_store, live_actions)

    def assess() -> _Plan | ProductProjection:
        return _assess_project(ports, valid_scope, attempt_id, valid_decision)

    result = _commit(ports, valid_scope, assess)
    if result.status == "UNKNOWN":
        return _ensure_recovering(ports, valid_scope, result)
    return result


def reconcile_product_attempt(
    scope: RunScope,
    attempt_id: str,
    reconciliation: AttemptReconciliation,
    decision: StepDecision,
    *,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    task_store: TaskStore,
    live_actions: LiveActionHistory | None = None,
) -> ProductProjection:
    """Resolve an UNKNOWN Attempt as FAILED with effects UNKNOWN, from a recorded decision.

    A RUNNER record is accepted only when every journaled ALLOW of the Attempt whose outcome is
    unknown is named by a confining rule the caller supplies; otherwise the user must record the
    decision (actor USER). The Task stays RECOVERING: resuming it is the runner's separate step.
    """
    valid_scope = _validate_scope(scope)
    valid_decision = _validate_model(decision, StepDecision)
    record = _validate_model(reconciliation, AttemptReconciliation)
    ports = _Ports(execution_store, invocation_history, task_store, live_actions)

    def assess() -> _Plan | ProductProjection:
        return _assess_reconcile(ports, valid_scope, attempt_id, record, valid_decision)

    return _commit(ports, valid_scope, assess)


def end_product_run(
    scope: RunScope,
    decision: RunDecision,
    *,
    execution_store: ExecutionStore,
    task_store: TaskStore,
) -> ProductProjection:
    """End the Run in an explicit state equal to its last Step's, once every Attempt is known.

    Requires every Step terminal, every Attempt terminal (an UNKNOWN Attempt must be reconciled
    first), the Task open and selecting this Run, and every Run artifact declared by the Task
    (publication is closed to a terminal Run).
    """
    valid_scope = _validate_scope(scope)
    valid_decision = _validate_model(decision, RunDecision)
    ports = _Ports(execution_store, None, task_store, None)

    def assess() -> _Plan | ProductProjection:
        return _assess_end(ports, valid_scope, valid_decision)

    return _commit(ports, valid_scope, assess)


# ---------------------------------------------------------------------------
# Shared write loop and loading
# ---------------------------------------------------------------------------


def _commit(
    ports: _Ports, scope: RunScope, assess: Callable[[], _Plan | ProductProjection]
) -> ProductProjection:
    # Advisory pass; nothing below this check has written yet.
    first = assess()
    if isinstance(first, ProductProjection):
        return first
    # Re-check on the exact head that becomes the CAS base (the M1-04h F1 rule).
    second = assess()
    if isinstance(second, ProductProjection):
        return second
    try:
        receipt = ports.execution_store.write_run_bundle(second.request)
    except ExecutionStoreConflict as error:
        raise ProductProjectionConflict("Product projection write was rejected") from error
    validate_execution_write_receipt(second.request, receipt)
    return _observation(
        second.request.bundle,
        scope,
        second.status,
        second.attempt_id,
        receipt.stored.storage_revision,
        second.fingerprint,
    )


def _observation(
    bundle: ExecutionBundle,
    scope: RunScope,
    status: ProductProjectionStatus,
    attempt_id: str | None,
    revision: int,
    fingerprint: str | None,
) -> ProductProjection:
    attempt = None
    step_state: TaskState | None = None
    if attempt_id is not None:
        attempt = next(item for item in bundle.attempts if item.attempt_id == attempt_id)
        step_state = next(item.state for item in bundle.steps if item.step_id == attempt.step_id)
    return ProductProjection(
        scope=scope,
        attempt_id=attempt_id,
        status=status,
        attempt_outcome=None if attempt is None else attempt.outcome,
        step_state=step_state,
        run_state=bundle.run.state,
        run_storage_revision=revision,
        receipt_fingerprint=fingerprint,
    )


def _validate_scope(scope: RunScope) -> RunScope:
    if not isinstance(scope, RunScope):
        raise TypeError("scope must be a RunScope")
    try:
        return RunScope.model_validate_json(scope.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("scope is not a valid RunScope") from error


def _validate_model[ModelT: ContractModel](value: ModelT, model: type[ModelT]) -> ModelT:
    if not isinstance(value, model):
        raise TypeError(f"value must be a {model.__name__}")
    try:
        return model.model_validate_json(value.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError(f"value is not a valid {model.__name__}") from error


def _load_bundle(ports: _Ports, scope: RunScope) -> StoredExecutionBundle:
    stored = ports.execution_store.get_run_bundle(scope)
    if stored is None:
        raise ProductProjectionIneligible("Run has no execution bundle")
    if not isinstance(stored, StoredExecutionBundle) or stored.scope != scope:
        raise StorageCorruptionError("execution store returned a mismatched Run bundle")
    if stored.bundle.task.runner_kind != "PRODUCT":
        raise ProductProjectionIneligible("the Run does not belong to a PRODUCT Task")
    return stored


def _load_attempt(ports: _Ports, scope: RunScope, attempt_id: str) -> _Loaded:
    stored = _load_bundle(ports, scope)
    attempt = next((item for item in stored.bundle.attempts if item.attempt_id == attempt_id), None)
    if attempt is None:
        raise ProductProjectionIneligible("the Run has no such Attempt")
    if ports.invocation_history is None:
        raise ProductProjectionIneligible("the invocation history is not available")
    invocation = ports.invocation_history.get_invocation_for_attempt(scope, attempt_id)
    if invocation is None:
        raise ProductProjectionIneligible("the Attempt has no retained invocation")
    if (
        not isinstance(invocation, ProviderInvocationRecord)
        or invocation.plan.request.scope != scope
        or invocation.plan.request.attempt_id != attempt_id
    ):
        raise StorageCorruptionError("invocation history returned a mismatched record")
    if invocation.phase == "PLANNED":
        raise ProductProjectionIneligible("the Attempt invocation has not been dispatched")
    live_entries: tuple[LiveActionEntry, ...] = ()
    if invocation.plan.live_actions != "NONE":
        if ports.live_actions is None:
            raise ProductProjectionIneligible("the live-action journal is not available")
        live_entries = ports.live_actions.get_live_actions_for_attempt(scope, attempt_id)
        if not isinstance(live_entries, tuple) or not all(
            isinstance(item, LiveActionEntry) for item in live_entries
        ):
            raise StorageCorruptionError("live action history returned invalid rows")
    return _Loaded(stored, attempt, invocation, live_entries)


def _load_task(ports: _Ports, scope: RunScope) -> StoredTaskRecord:
    key = TaskKey(project_id=scope.project_id, task_id=scope.task_id)
    head = ports.task_store.get_task(key)
    if head is None:
        raise ProductProjectionIneligible("Task does not exist")
    if not isinstance(head, StoredTaskRecord) or head.key != key:
        raise StorageCorruptionError("Task store returned a mismatched Task head")
    return head


def _require_open_task(
    ports: _Ports,
    scope: RunScope,
    *,
    declared_artifacts: ExecutionBundle | None = None,
    forbid_review: bool = True,
) -> StoredTaskRecord:
    head = _load_task(ports, scope)
    if forbid_review and head.review is not None:
        raise ProductProjectionIneligible(
            "a stored review decision forbids further Step, Attempt and Run decisions"
        )
    if head.current_run != scope:
        raise ProductProjectionIneligible("the Run is not the Task's selected Run")
    if head.task.runner_kind != "PRODUCT":
        raise ProductProjectionIneligible("the Task is not a PRODUCT Task")
    if head.task.state not in _OPEN_TASK_STATES:
        raise ProductProjectionIneligible("Task state does not permit Run projection")
    if declared_artifacts is not None:
        declared = (*head.task.result_artifact_refs, *head.task.validation_artifact_refs)
        for artifact in declared_artifacts.artifacts:
            reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
            if reference not in declared:
                raise ProductProjectionIneligible(
                    "a Run artifact is not declared by the Task; re-invoke its publication first"
                )
    return head


def _write_id(scope: RunScope, expected_revision: int, target: ExecutionBundle) -> str:
    payload = {
        "encoding": _ENCODING,
        "scope": scope.model_dump(mode="json"),
        "expected_revision": expected_revision,
        "bundle": target.model_dump(mode="json"),
    }
    return "pp." + _digest32(payload)


def _digest32(payload: object) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    return base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii").rstrip("=").lower()


# ---------------------------------------------------------------------------
# Attempt projection
# ---------------------------------------------------------------------------


def _assess_project(
    ports: _Ports, scope: RunScope, attempt_id: str, decision: StepDecision
) -> _Plan | ProductProjection:
    if decision.kind != "CONTINUE" and _load_task(ports, scope).review is not None:
        # The review judges completed work; CANCEL, SWITCH and END are refused even as replays.
        raise ProductProjectionIneligible(
            "a stored review decision forbids a Step END, CANCEL or SWITCH"
        )
    loaded = _load_attempt(ports, scope, attempt_id)
    bundle = loaded.stored.bundle
    attempt = loaded.attempt
    invocation = loaded.invocation
    receipt = invocation.receipt
    fingerprint = None if receipt is None else receipt.fingerprint
    if attempt.reconciliation is not None:
        raise ProductProjectionIneligible("the Attempt is already reconciled")

    if not receipt_is_settled(invocation):
        if decision.kind != "CONTINUE":
            raise ProductProjectionIneligible("an unsettled Attempt allows no Step decision")
        if attempt.outcome in _KNOWN_OUTCOMES:
            raise ProductProjectionInconsistentEvidence(
                "a terminal Attempt has an unsettled retained receipt"
            )
        target = _mark_unknown(bundle, attempt)
        if target == bundle:
            return _observation(
                bundle, scope, "UNKNOWN", attempt_id, loaded.stored.storage_revision, fingerprint
            )
        status: ProductProjectionStatus = "UNKNOWN"
    else:
        if attempt.outcome == "UNKNOWN":
            raise ProductProjectionInconsistentEvidence(
                "an UNKNOWN Attempt has a settled receipt; reconcile or investigate it"
            )
        target = _derive_settled(loaded, decision)
        if target == bundle:
            return _observation(
                bundle,
                scope,
                "ALREADY_PROJECTED",
                attempt_id,
                loaded.stored.storage_revision,
                fingerprint,
            )
        status = "PROJECTED"
    _require_open_task(ports, scope)
    if bundle.run.state in _TERMINAL_STATES:
        raise ProductProjectionIneligible("the Run is already terminal")
    _verify_attempt_diff(bundle, target, attempt_id)
    request = ExecutionWriteRequest(
        write_id=_write_id(scope, loaded.stored.storage_revision, target),
        bundle=target,
        expected_revision=loaded.stored.storage_revision,
    )
    return _Plan(request=request, status=status, attempt_id=attempt_id, fingerprint=fingerprint)


def _mark_unknown(bundle: ExecutionBundle, attempt: AttemptRecord) -> ExecutionBundle:
    """Attempt UNKNOWN; nothing else changes (an unknown outcome supplies no new timestamps)."""
    if attempt.outcome == "UNKNOWN":
        return bundle
    data = _dump(bundle)
    index = _attempt_index(bundle, attempt.attempt_id)
    data["attempts"][index]["outcome"] = "UNKNOWN"
    return _validated(data)


def _derive_settled(loaded: _Loaded, decision: StepDecision) -> ExecutionBundle:
    bundle = loaded.stored.bundle
    attempt = loaded.attempt
    invocation = loaded.invocation
    receipt = invocation.receipt
    assert receipt is not None
    response = receipt.response
    result = response.exchange.result
    assert result is not None
    _require_consistent_effects(result, response.actions, invocation)
    bundle_actions = {item.intent.action_id: item for item in bundle.actions}
    _check_response_actions(result, response.actions, bundle_actions, invocation.plan, loaded)
    _check_published_evidence(bundle, result, response.actions)
    _check_chronology(attempt, result)
    finished = result.finished_at
    assert finished is not None

    data = _dump(bundle)
    by_id = {item.intent.action_id: item for item in response.actions}
    projected_updates: list[datetime] = []
    actions: list[dict[str, Any]] = []
    for current in bundle.actions:
        record = by_id.get(current.intent.action_id)
        if record is None:
            actions.append(current.model_dump(mode="python"))
            continue
        merged = current.model_dump(mode="python")
        merged["outcome"] = record.outcome
        merged["dispatched_at"] = record.dispatched_at
        merged["finished_at"] = record.finished_at
        merged["result_artifact_ids"] = record.result_artifact_ids
        merged["updated_at"] = max(current.updated_at, record.updated_at)
        try:
            projected = ActionRecord.model_validate(merged)
        except (ValidationError, ValueError) as error:
            raise ProductProjectionInconsistentEvidence(
                "retained evidence cannot be projected into valid Action records"
            ) from error
        untouched = (
            current.outcome == "PLANNED"
            and current.dispatched_at is None
            and current.finished_at is None
            and not current.result_artifact_ids
        )
        if not untouched and projected != current:
            raise ProductProjectionInconsistentEvidence(
                "an Action already holds facts that differ from the retained response"
            )
        projected_updates.append(projected.updated_at)
        actions.append(projected.model_dump(mode="python"))
    data["actions"] = actions

    index = _attempt_index(bundle, attempt.attempt_id)
    updated = dict(data["attempts"][index])
    updated["outcome"] = result.outcome
    updated["started_at"] = result.started_at
    updated["finished_at"] = finished
    updated["updated_at"] = max(attempt.updated_at, finished, *projected_updates)
    data["attempts"][index] = updated
    _apply_step_decision(data, bundle, attempt, updated, decision)
    return _validated(data)


def _apply_step_decision(
    data: dict[str, Any],
    bundle: ExecutionBundle,
    attempt: AttemptRecord,
    updated_attempt: dict[str, Any],
    decision: StepDecision,
) -> None:
    """Apply the Step decision to the bundle dump, idempotently; derive Run and Task stamps."""
    step_index = next(i for i, item in enumerate(bundle.steps) if item.step_id == attempt.step_id)
    step = bundle.steps[step_index]
    step_data = dict(data["steps"][step_index])
    stamp = max(step.updated_at, updated_attempt["updated_at"])
    step_data["updated_at"] = stamp
    new_step: StepRecord | None = None

    if decision.kind == "CONTINUE":
        if step.state in _TERMINAL_STATES:
            raise ProductProjectionIneligible("the Step is already terminal")
    else:
        end_state, reason = _step_end(attempt, updated_attempt["outcome"], decision)
        _require_final_attempt(
            bundle, step, attempt, step_index, last_step=step.state not in _TERMINAL_STATES
        )
        if step.state in _TERMINAL_STATES:
            if step.state != end_state or step.end_reason != reason:
                raise ProductProjectionInconsistentEvidence(
                    "the Step already ended differently from this decision"
                )
        else:
            step_data["state"] = end_state
            step_data["finished_at"] = updated_attempt["finished_at"]
            if reason is not None:
                step_data["end_reason"] = reason
        if decision.kind == "SWITCH":
            new_step = _build_next_step(bundle, step, decision, updated_attempt["finished_at"])
            existing = next(
                (item for item in bundle.steps if item.step_id == new_step.step_id), None
            )
            if existing is not None:
                if existing != new_step:
                    raise ProductProjectionInconsistentEvidence(
                        "the next Step exists with different facts"
                    )
                new_step = None
    data["steps"][step_index] = step_data
    latest = [updated_attempt["updated_at"], step_data["updated_at"]]
    if new_step is not None:
        data["steps"] = [*data["steps"], new_step.model_dump(mode="python")]
        latest.append(new_step.updated_at)
    _stamp_run_and_task(data, bundle, max(latest))


def _stamp_run_and_task(data: dict[str, Any], bundle: ExecutionBundle, latest: datetime) -> None:
    run = dict(data["run"])
    run["updated_at"] = max(bundle.run.updated_at, latest)
    data["run"] = run
    task = dict(data["task"])
    task["updated_at"] = max(bundle.task.updated_at, run["updated_at"])
    data["task"] = task


def _step_end(
    attempt: AttemptRecord, outcome: str, decision: StepDecision
) -> tuple[TaskState, StepEndReason | None]:
    end_state = _STEP_STATE_FOR_OUTCOME.get(outcome)
    if end_state is None:
        raise ProductProjectionIneligible("a Step ends only from a known Attempt outcome")
    if decision.kind == "CANCEL":
        return "CANCELLED", None
    if decision.kind == "SWITCH":
        if outcome != "FAILED":
            raise ProductProjectionIneligible("a SWITCH decision follows a FAILED Attempt")
        return "FAILED", "QUOTA"
    if decision.end_reason is not None and end_state != "FAILED":
        raise ProductProjectionIneligible("an end_reason requires a FAILED Attempt")
    return end_state, decision.end_reason


def _require_final_attempt(
    bundle: ExecutionBundle,
    step: StepRecord,
    attempt: AttemptRecord,
    step_index: int,
    *,
    last_step: bool,
) -> None:
    # A Step that already ended (a re-invoked decision) is no longer the last Step once a
    # SWITCH opened its successor; the check applies when the decision first ends it.
    if last_step and step_index != len(bundle.steps) - 1:
        raise ProductProjectionIneligible("only the last Step of a Run can end or switch")
    siblings = [item for item in bundle.attempts if item.step_id == step.step_id]
    if attempt.attempt_number != max(item.attempt_number for item in siblings):
        raise ProductProjectionIneligible("only the final Attempt of a Step can end or switch it")
    if any(
        item.attempt_id != attempt.attempt_id and item.outcome not in _KNOWN_OUTCOMES
        for item in siblings
    ):
        raise ProductProjectionIneligible("every other Attempt of the Step must be terminal")


def _build_next_step(
    bundle: ExecutionBundle, step: StepRecord, decision: StepDecision, ended_at: datetime
) -> StepRecord:
    assert decision.next_step_id and decision.next_agent_id and decision.decided_at
    assert decision.next_description is not None
    agents = {item.agent_id: item for item in bundle.snapshot.agents}
    current = agents.get(step.agent_id) if step.agent_id is not None else None
    target = agents.get(decision.next_agent_id)
    if current is None or target is None:
        raise ProductProjectionIneligible("the Agents of a SWITCH must resolve in the snapshot")
    if target.agent_id == current.agent_id:
        raise ProductProjectionIneligible("a SWITCH names another Agent")
    if (target.role_id, target.role_revision) != (current.role_id, current.role_revision):
        raise ProductProjectionIneligible("a SWITCH stays within the Role of the Step")
    if decision.decided_at < ended_at:
        raise ProductProjectionInconsistentEvidence("the next Step precedes the end of the last")
    try:
        return StepRecord(
            step_id=decision.next_step_id,
            scope=bundle.run.scope,
            description=decision.next_description,
            agent_id=target.agent_id,
            state="PENDING",
            created_at=decision.decided_at,
            updated_at=decision.decided_at,
        )
    except (ValidationError, ValueError) as error:
        raise ProductProjectionInconsistentEvidence("the next Step is not valid") from error


def _require_consistent_effects(
    result: ProviderExecutionResult,
    actions: tuple[ActionRecord, ...],
    invocation: ProviderInvocationRecord,
) -> None:
    succeeded = {item.intent.action_id for item in actions if item.outcome == "SUCCEEDED"}
    if result.effects == "NONE" and succeeded:
        raise ProductProjectionInconsistentEvidence("effects NONE contradicts a SUCCEEDED action")
    if result.effects == "COMPLETE":
        planned = {item.action_id for item in invocation.plan.actions}
        if not planned <= succeeded:
            raise ProductProjectionInconsistentEvidence(
                "effects COMPLETE without a SUCCEEDED record for every planned action"
            )


def _check_response_actions(
    result: ProviderExecutionResult,
    actions: tuple[ActionRecord, ...],
    bundle_actions: dict[str, ActionRecord],
    plan: ProviderInvocationPlan,
    loaded: _Loaded,
) -> None:
    try:
        # Planned or journaled live intents of this invocation only, in journal order.
        validate_response_actions(plan, actions, loaded.live_entries)
    except ValueError as error:
        raise ProductProjectionInconsistentEvidence(
            "a response action is neither planned nor journaled for this invocation"
        ) from error
    for record in actions:
        current = bundle_actions.get(record.intent.action_id)
        if current is None or current.intent != record.intent:
            raise ProductProjectionInconsistentEvidence(
                "a response action is absent from the Run or has a different intent"
            )
        if current.intent.attempt_id != loaded.attempt.attempt_id:
            raise ProductProjectionInconsistentEvidence(
                "a response action belongs to another Attempt"
            )
        for stamp in (record.dispatched_at, record.finished_at):
            if stamp is None:
                continue
            if (
                stamp < current.created_at
                or (result.started_at is not None and stamp < result.started_at)
                or stamp > result.observed_at
                or (result.finished_at is not None and stamp > result.finished_at)
            ):
                raise ProductProjectionInconsistentEvidence(
                    "a response action time is outside its Action or result window"
                )


def _check_published_evidence(
    bundle: ExecutionBundle,
    result: ProviderExecutionResult,
    actions: tuple[ActionRecord, ...],
) -> None:
    records = {item.artifact_id: item for item in bundle.artifacts}
    for reference in result.artifacts:
        found = records.get(reference.artifact_id)
        if found is None or found.scope != reference.scope:
            raise ProductProjectionIneligible("a provider-declared artifact is not published yet")
    for record in actions:
        for artifact_id in record.result_artifact_ids:
            found = records.get(artifact_id)
            if found is None or found.scope != bundle.run.scope:
                raise ProductProjectionIneligible("an action result artifact is not published yet")


def _check_chronology(attempt: AttemptRecord, result: ProviderExecutionResult) -> None:
    if attempt.started_at is not None and attempt.started_at != result.started_at:
        raise ProductProjectionInconsistentEvidence("Attempt started_at differs from the result")
    if result.started_at is not None and result.started_at < attempt.created_at:
        raise ProductProjectionInconsistentEvidence("result started_at precedes the Attempt")
    finished = result.finished_at
    if finished is None or finished < attempt.created_at:
        raise ProductProjectionInconsistentEvidence("result finished_at precedes the Attempt")
    if attempt.started_at is not None and finished < attempt.started_at:
        raise ProductProjectionInconsistentEvidence("result finished_at precedes Attempt start")


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _assess_reconcile(
    ports: _Ports,
    scope: RunScope,
    attempt_id: str,
    record: AttemptReconciliation,
    decision: StepDecision,
) -> _Plan | ProductProjection:
    loaded = _load_attempt(ports, scope, attempt_id)
    bundle = loaded.stored.bundle
    attempt = loaded.attempt
    invocation = loaded.invocation
    receipt = invocation.receipt
    fingerprint = None if receipt is None else receipt.fingerprint
    if attempt.reconciliation is not None:
        if attempt.reconciliation != record:
            raise ProductProjectionInconsistentEvidence(
                "the Attempt was reconciled with a different record"
            )
    elif attempt.outcome != "UNKNOWN":
        raise ProductProjectionIneligible(
            "only an UNKNOWN Attempt can be reconciled; project it first"
        )
    if receipt_is_settled(invocation):
        raise ProductProjectionInconsistentEvidence(
            "the Attempt has a settled receipt; project it instead of reconciling"
        )
    if record.decided_at < attempt.created_at or (
        attempt.started_at is not None and record.decided_at < attempt.started_at
    ):
        raise ProductProjectionInconsistentEvidence("the reconciliation precedes the Attempt")
    if attempt.reconciliation is None:
        _require_automatic_precondition(loaded, record)

    target = _derive_reconciled(loaded, record, decision)
    if target == bundle:
        return _observation(
            bundle,
            scope,
            "ALREADY_RECONCILED",
            attempt_id,
            loaded.stored.storage_revision,
            fingerprint,
        )
    _require_open_task(ports, scope)
    if bundle.run.state in _TERMINAL_STATES:
        raise ProductProjectionIneligible("the Run is already terminal")
    _verify_attempt_diff(bundle, target, attempt_id)
    request = ExecutionWriteRequest(
        write_id=_write_id(scope, loaded.stored.storage_revision, target),
        bundle=target,
        expected_revision=loaded.stored.storage_revision,
    )
    return _Plan(
        request=request, status="RECONCILED", attempt_id=attempt_id, fingerprint=fingerprint
    )


def _require_automatic_precondition(loaded: _Loaded, record: AttemptReconciliation) -> None:
    """A RUNNER record needs every unknown-outcome authorized action confined by a named rule.

    Authorized actions are the journaled live ALLOWs and the planned actions; the journal's own
    closure check repeats this rule.
    """
    try:
        unknown = unknown_outcome_action_ids(loaded.invocation, loaded.live_entries)
    except ValueError as error:
        raise ProductProjectionInconsistentEvidence("the live-action journal is invalid") from error
    confined = {rule.action_id for rule in record.confining_rules}
    if not confined <= unknown:
        raise ProductProjectionInconsistentEvidence(
            "a confining rule names an action that is not authorized with an unknown outcome"
        )
    if record.actor_kind == "RUNNER" and not unknown <= confined:
        raise ProductProjectionIneligible(
            "an authorized action with an unknown outcome is not confined by a rule; "
            "the user must reconcile"
        )


def _derive_reconciled(
    loaded: _Loaded, record: AttemptReconciliation, decision: StepDecision
) -> ExecutionBundle:
    bundle = loaded.stored.bundle
    attempt = loaded.attempt
    data = _dump(bundle)
    actions: list[dict[str, Any]] = []
    for current in bundle.actions:
        item = current.model_dump(mode="python")
        if (
            current.intent.attempt_id == attempt.attempt_id
            and current.outcome not in _SETTLED_ACTION_OUTCOMES
        ):
            item["outcome"] = "UNKNOWN"
        actions.append(item)
    data["actions"] = actions
    index = _attempt_index(bundle, attempt.attempt_id)
    updated = dict(data["attempts"][index])
    updated["outcome"] = "FAILED"
    updated["finished_at"] = record.decided_at
    updated["updated_at"] = max(attempt.updated_at, record.decided_at)
    updated["reconciliation"] = record.model_dump(mode="python")
    data["attempts"][index] = updated
    _apply_step_decision(data, bundle, attempt, updated, decision)
    return _validated(data)


# ---------------------------------------------------------------------------
# Run end
# ---------------------------------------------------------------------------


def _assess_end(ports: _Ports, scope: RunScope, decision: RunDecision) -> _Plan | ProductProjection:
    stored = _load_bundle(ports, scope)
    bundle = stored.bundle
    steps = bundle.steps
    if steps:
        if any(item.state not in _TERMINAL_STATES for item in steps):
            raise ProductProjectionIneligible("every Step must be terminal before the Run ends")
        if steps[-1].state != decision.state:
            raise ProductProjectionIneligible("the Run ends in the state of its last Step")
    elif decision.state == "COMPLETED":
        raise ProductProjectionIneligible("a COMPLETED Run needs a Step")
    if any(item.outcome not in _KNOWN_OUTCOMES for item in bundle.attempts):
        raise ProductProjectionIneligible("every Attempt must be terminal; reconcile UNKNOWN ones")

    target = _derive_end(bundle, decision)
    if target == bundle:
        return _observation(bundle, scope, "ALREADY_ENDED", None, stored.storage_revision, None)
    if bundle.run.state in _TERMINAL_STATES:
        raise ProductProjectionInconsistentEvidence("the Run already ended differently")
    head = _require_open_task(ports, scope, declared_artifacts=bundle, forbid_review=False)
    if head.review is not None and decision.state != "COMPLETED":
        raise ProductProjectionIneligible("a stored review decision allows only a COMPLETED Run")
    before = bundle.model_dump(mode="python")
    after = target.model_dump(mode="python")
    for data in (before, after):
        for field in ("state", "finished_at", "updated_at", "end_reason"):
            data["run"].pop(field, None)
        data["task"].pop("updated_at")
    if before != after:
        raise ProductProjectionError("Run end changed fields outside the ending set")
    request = ExecutionWriteRequest(
        write_id=_write_id(scope, stored.storage_revision, target),
        bundle=target,
        expected_revision=stored.storage_revision,
    )
    return _Plan(request=request, status="RUN_ENDED", attempt_id=None, fingerprint=None)


def _derive_end(bundle: ExecutionBundle, decision: RunDecision) -> ExecutionBundle:
    data = _dump(bundle)
    run = dict(data["run"])
    finished = max(
        bundle.run.updated_at, decision.decided_at, *(item.updated_at for item in bundle.steps)
    )
    if bundle.run.state in _TERMINAL_STATES:
        finished = bundle.run.finished_at or finished
    run["state"] = decision.state
    run["finished_at"] = finished
    run["updated_at"] = max(bundle.run.updated_at, finished)
    if decision.end_reason is not None:
        run["end_reason"] = decision.end_reason
    else:
        run.pop("end_reason", None)
    data["run"] = run
    task = dict(data["task"])
    task["updated_at"] = max(bundle.task.updated_at, run["updated_at"])
    data["task"] = task
    return _validated(data)


# ---------------------------------------------------------------------------
# Task RECOVERING after an UNKNOWN Attempt
# ---------------------------------------------------------------------------


def _ensure_recovering(
    ports: _Ports, scope: RunScope, result: ProductProjection
) -> ProductProjection:
    head = _load_task(ports, scope)
    if head.current_run != scope or head.task.runner_kind != "PRODUCT":
        raise ProductProjectionIneligible("the Run is not a PRODUCT Task's selected Run")
    state = head.task.state
    if state != "RECOVERING":
        if state not in _RECOVERABLE_TASK_STATES:
            raise ProductProjectionIneligible("Task state does not permit recovery")
        stored = _load_bundle(ports, scope)
        data = head.task.model_dump(mode="python")
        data.update(
            state="RECOVERING",
            updated_at=max(head.task.updated_at, stored.bundle.run.updated_at),
        )
        try:
            task = TaskRecord.model_validate(data)
        except (ValidationError, ValueError) as error:
            raise ProductProjectionInconsistentEvidence(
                "the Task cannot form a valid RECOVERING record"
            ) from error
        request = TaskWriteRequest(
            write_id="prc."
            + _digest32(
                {
                    "encoding": _ENCODING,
                    "key": head.key.model_dump(mode="json"),
                    "task": task.model_dump(mode="json"),
                    "expected_revision": head.storage_revision,
                    "reason": _RECOVERING_REASON,
                }
            ),
            task=task,
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason=_RECOVERING_REASON,
            expected_revision=head.storage_revision,
            review=head.review,
        )
        try:
            receipt = ports.task_store.write_task(request)
        except TaskStoreConflict as error:
            raise ProductProjectionConflict("Task recovery write was rejected") from error
        validate_task_write_receipt(request, receipt)
        state = receipt.stored.task.state
    return result.model_copy(update={"task_state": state})


# ---------------------------------------------------------------------------
# Shared bundle helpers
# ---------------------------------------------------------------------------


def _dump(bundle: ExecutionBundle) -> dict[str, Any]:
    """The bundle as a mutable dump with list-valued collections."""
    data = bundle.model_dump(mode="python")
    for name in ("steps", "attempts", "actions", "approvals", "artifacts"):
        data[name] = list(data[name])
    return data


def _attempt_index(bundle: ExecutionBundle, attempt_id: str) -> int:
    return next(i for i, item in enumerate(bundle.attempts) if item.attempt_id == attempt_id)


def _validated(data: dict[str, Any]) -> ExecutionBundle:
    try:
        return ExecutionBundle.model_validate(data)
    except (ValidationError, ValueError) as error:
        raise ProductProjectionInconsistentEvidence(
            "retained evidence cannot be projected into valid execution records"
        ) from error


_ATTEMPT_FIELDS = ("outcome", "started_at", "finished_at", "updated_at", "reconciliation")
_ACTION_FIELDS = ("outcome", "dispatched_at", "finished_at", "result_artifact_ids", "updated_at")
_STEP_FIELDS = ("state", "finished_at", "updated_at", "end_reason")


def _verify_attempt_diff(
    original: ExecutionBundle, updated: ExecutionBundle, attempt_id: str
) -> None:
    """Only the projected Attempt, its Actions, its Step, an opened next Step and stamps change."""
    before = original.model_dump(mode="python")
    after = updated.model_dump(mode="python")
    index = _attempt_index(original, attempt_id)
    step_id = original.attempts[index].step_id
    step_index = next(i for i, item in enumerate(original.steps) if item.step_id == step_id)
    if len(after["steps"]) < len(before["steps"]):
        raise ProductProjectionError("Product projection removed a Step")
    opened = after["steps"][len(before["steps"]) :]
    if len(opened) > 1:
        raise ProductProjectionError("Product projection opened more than one Step")
    after["steps"] = after["steps"][: len(before["steps"])]
    for data in (before, after):
        for field in _ATTEMPT_FIELDS:
            data["attempts"][index].pop(field, None)
        for item in data["actions"]:
            for field in _ACTION_FIELDS:
                item.pop(field, None)
        for field in _STEP_FIELDS:
            data["steps"][step_index].pop(field, None)
        data["run"].pop("updated_at")
        data["task"].pop("updated_at")
    if before != after:
        raise ProductProjectionError("Product projection changed fields outside the projected set")
    if updated.run.updated_at < original.run.updated_at:
        raise ProductProjectionError("Product projection moved updated_at backwards")


__all__ = [
    "ProductProjection",
    "ProductProjectionConflict",
    "ProductProjectionError",
    "ProductProjectionInconsistentEvidence",
    "ProductProjectionIneligible",
    "ProductProjectionStatus",
    "RunDecision",
    "StepDecision",
    "end_product_run",
    "project_product_attempt",
    "reconcile_product_attempt",
]
