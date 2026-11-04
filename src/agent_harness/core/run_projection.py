"""Terminal Run projection of a retained provider invocation receipt with one CAS write."""

from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, ValidationError, model_validator

from agent_harness.contracts import (
    ActionRecord,
    ArtifactReference,
    AttemptRecord,
    ExecutionBundle,
    ProviderExecutionResult,
    RunScope,
)
from agent_harness.contracts.common import ContractModel
from agent_harness.contracts.execution import TaskState
from agent_harness.state import (
    ExecutionStore,
    ExecutionStoreConflict,
    ExecutionWriteRequest,
    StorageCorruptionError,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskKey,
    TaskStore,
    validate_execution_write_receipt,
)
from agent_harness.state.invocations import (
    LiveActionEntry,
    LiveActionHistory,
    ProviderInvocationHistory,
    ProviderInvocationPlan,
    ProviderInvocationRecord,
    validate_response_actions,
)

ProjectionStatus = Literal["PROJECTED", "ALREADY_PROJECTED", "NEEDS_RECONCILIATION"]

_Sha256 = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
_TERMINAL_STATES = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
_PROJECTABLE_TASK_STATES = frozenset(
    {"RUNNING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL", "RECOVERING"}
)
_STATE_FOR_OUTCOME: dict[str, TaskState] = {
    "SUCCEEDED": "COMPLETED",
    "FAILED": "FAILED",
    "CANCELLED": "CANCELLED",
}
_SETTLED_ACTION_OUTCOMES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
_ENCODING = "agent-harness-run-terminal-projection-v1"


class RunProjectionError(Exception):
    """Base class for portable terminal Run projection failures."""


class RunProjectionIneligible(RunProjectionError):
    """The current stored state does not permit projection; nothing was written."""


class RunProjectionInconsistentEvidence(RunProjectionError):
    """Retained evidence contradicts the stored Run or itself; nothing was written."""


class RunProjectionConflict(RunProjectionError):
    """A compare-and-swap was lost or history conflicts; the store error is chained."""


class RunTerminalProjection(ContractModel):
    """Observation of one terminal Run projection attempt, not Task completion."""

    scope: RunScope
    status: ProjectionStatus
    run_state: TaskState | None = None
    run_storage_revision: int = Field(strict=True, gt=0)
    receipt_fingerprint: _Sha256 | None = None

    @model_validator(mode="after")
    def validate_status(self) -> RunTerminalProjection:
        if self.status == "NEEDS_RECONCILIATION":
            if self.run_state is not None:
                raise ValueError("a run needing reconciliation has no projected state")
        elif self.run_state not in _TERMINAL_STATES or self.receipt_fingerprint is None:
            raise ValueError("a projected run requires a terminal state and receipt fingerprint")
        return self


@dataclass(frozen=True)
class _Ports:
    execution_store: ExecutionStore
    invocation_history: ProviderInvocationHistory
    task_store: TaskStore
    live_actions: LiveActionHistory | None = None


@dataclass(frozen=True)
class _Plan:
    request: ExecutionWriteRequest
    target: ExecutionBundle
    fingerprint: str


class _NeedsReconciliation(Exception):
    """Internal signal: retained facts do not establish a settled terminal outcome."""


def project_terminal_run(
    scope: RunScope,
    *,
    execution_store: ExecutionStore,
    invocation_history: ProviderInvocationHistory,
    task_store: TaskStore,
    live_actions: LiveActionHistory | None = None,
) -> RunTerminalProjection:
    """Project the retained invocation receipt of a settled one-Attempt Run, once.

    `live_actions` supplies the journal of a provider-requested-actions invocation; without it
    such an invocation is not eligible.
    """
    valid_scope = _validate_scope(scope)
    ports = _Ports(execution_store, invocation_history, task_store, live_actions)

    # Advisory pass; nothing below this check has written yet.
    first = _assess(ports, valid_scope)
    if isinstance(first, RunTerminalProjection):
        return first

    # Re-check on the exact head that becomes the CAS base (the M1-04h F1 rule).
    second = _assess(ports, valid_scope)
    if isinstance(second, RunTerminalProjection):
        return second
    try:
        receipt = ports.execution_store.write_run_bundle(second.request)
    except ExecutionStoreConflict as error:
        raise RunProjectionConflict("Run projection write was rejected") from error
    validate_execution_write_receipt(second.request, receipt)
    return RunTerminalProjection(
        scope=valid_scope,
        status="PROJECTED",
        run_state=second.target.run.state,
        run_storage_revision=receipt.stored.storage_revision,
        receipt_fingerprint=second.fingerprint,
    )


def is_terminal_projection_fixed_point(
    bundle: ExecutionBundle,
    invocation: ProviderInvocationRecord,
    live_entries: tuple[LiveActionEntry, ...] = (),
) -> bool:
    """Report, without any store access, whether a bundle equals its receipt's projection target.

    True only for a terminal one-Step, one-Attempt bundle of the invocation's own Attempt, with a
    projected checkpoint reference and a RECEIVED invocation, whose settled retained receipt
    derives exactly the stored bundle. Unsettled, contradictory or unpublished evidence is not a
    fixed point and never raises a projection error here. The journal rows of a live-action
    invocation are given explicitly; without them its journaled actions are not accepted.
    """
    if not isinstance(bundle, ExecutionBundle) or not isinstance(
        invocation, ProviderInvocationRecord
    ):
        raise TypeError("bundle and invocation must be an ExecutionBundle and invocation record")
    if len(bundle.steps) != 1 or len(bundle.attempts) != 1:
        return False
    request = invocation.plan.request
    if (
        request.scope != bundle.run.scope
        or request.attempt_id != bundle.attempts[0].attempt_id
        or invocation.phase != "RECEIVED"
        or bundle.run.checkpoint_ref is None
        or bundle.run.state not in _TERMINAL_STATES
    ):
        return False
    try:
        return _derive(bundle, invocation, live_entries) == bundle
    except (_NeedsReconciliation, RunProjectionError):
        return False


def is_settled_known_outcome(invocation: ProviderInvocationRecord) -> bool:
    """Report, without any store access, whether a retained receipt is a settled known outcome.

    True only when the invocation retains a receipt whose result outcome is SUCCEEDED, FAILED or
    CANCELLED, whose process terminated, whose effects are known and whose actions are settled:
    the same M1-04i rules (`_require_settled`) and effect consistency rules
    (`_require_consistent_effects`) that decide a terminal Run projection. A missing receipt or an
    unsettled outcome is False. A receipt whose effects contradict its action records raises
    RunProjectionInconsistentEvidence, as the projection would.
    """
    if not isinstance(invocation, ProviderInvocationRecord):
        raise TypeError("invocation must be a ProviderInvocationRecord")
    receipt = invocation.receipt
    if receipt is None:
        return False
    response = receipt.response
    result = response.exchange.result
    try:
        _require_settled(result, response.actions)
    except _NeedsReconciliation:
        return False
    assert result is not None
    _require_consistent_effects(result, response.actions, invocation)
    return True


def _validate_scope(scope: RunScope) -> RunScope:
    if not isinstance(scope, RunScope):
        raise TypeError("scope must be a RunScope")
    try:
        return RunScope.model_validate_json(scope.model_dump_json())
    except (ValidationError, ValueError, TypeError) as error:
        raise ValueError("scope is not a valid RunScope") from error


def _assess(ports: _Ports, scope: RunScope) -> _Plan | RunTerminalProjection:
    stored = _load_bundle(ports, scope)
    bundle = stored.bundle
    attempt = _require_shape(bundle)
    invocation = _load_invocation(ports, scope, attempt)
    live_entries = _load_live_entries(ports, scope, attempt, invocation)

    # Fixed point first, before any Task-head check.
    if (
        invocation.phase == "RECEIVED"
        and bundle.run.checkpoint_ref is not None
        and bundle.run.state in _TERMINAL_STATES
    ):
        try:
            existing_target = _derive(bundle, invocation, live_entries)
        except _NeedsReconciliation:
            existing_target = None
        if existing_target is not None and existing_target == bundle:
            return _observation(scope, "ALREADY_PROJECTED", stored, invocation, bundle.run.state)

    # Invocation phase before the checkpoint reference.
    if invocation.phase == "PLANNED":
        raise RunProjectionIneligible("the Attempt invocation has not been dispatched")
    if invocation.phase == "DISPATCHED" or invocation.receipt is None:
        return _observation(scope, "NEEDS_RECONCILIATION", stored, invocation, None)
    if bundle.run.checkpoint_ref is None:
        raise RunProjectionIneligible("Run has no projected checkpoint")

    step = bundle.steps[0]
    if (
        bundle.run.state in _TERMINAL_STATES
        or step.state in _TERMINAL_STATES
        or attempt.outcome not in {"PENDING", "RUNNING"}
    ):
        raise RunProjectionInconsistentEvidence(
            "terminal Run, Step or Attempt state differs from the retained receipt projection"
        )
    _check_publication_complete(ports, scope, bundle)
    try:
        target = _derive(bundle, invocation, live_entries)
    except _NeedsReconciliation:
        return _observation(scope, "NEEDS_RECONCILIATION", stored, invocation, None)
    _verify_projection_diff(bundle, target)
    request = ExecutionWriteRequest(
        write_id=_write_id(scope, stored.storage_revision, target),
        bundle=target,
        expected_revision=stored.storage_revision,
    )
    return _Plan(request=request, target=target, fingerprint=invocation.receipt.fingerprint)


def _observation(
    scope: RunScope,
    status: ProjectionStatus,
    stored: StoredExecutionBundle,
    invocation: ProviderInvocationRecord,
    run_state: TaskState | None,
) -> RunTerminalProjection:
    fingerprint = None if invocation.receipt is None else invocation.receipt.fingerprint
    return RunTerminalProjection(
        scope=scope,
        status=status,
        run_state=run_state,
        run_storage_revision=stored.storage_revision,
        receipt_fingerprint=fingerprint,
    )


def _load_bundle(ports: _Ports, scope: RunScope) -> StoredExecutionBundle:
    stored = ports.execution_store.get_run_bundle(scope)
    if stored is None:
        raise RunProjectionIneligible("Run has no execution bundle")
    if not isinstance(stored, StoredExecutionBundle) or stored.scope != scope:
        raise StorageCorruptionError("execution store returned a mismatched Run bundle")
    return stored


def _require_shape(bundle: ExecutionBundle) -> AttemptRecord:
    if len(bundle.steps) != 1 or len(bundle.attempts) != 1:
        raise RunProjectionIneligible("projection supports exactly one Step and one Attempt")
    attempt = bundle.attempts[0]
    if attempt.step_id != bundle.steps[0].step_id:
        raise RunProjectionIneligible("the Attempt does not belong to the only Step")
    return attempt


def _load_invocation(
    ports: _Ports, scope: RunScope, attempt: AttemptRecord
) -> ProviderInvocationRecord:
    invocation = ports.invocation_history.get_invocation_for_attempt(scope, attempt.attempt_id)
    if invocation is None:
        raise RunProjectionIneligible("the Attempt has no retained invocation")
    if (
        not isinstance(invocation, ProviderInvocationRecord)
        or invocation.plan.request.scope != scope
        or invocation.plan.request.attempt_id != attempt.attempt_id
    ):
        raise StorageCorruptionError("invocation history returned a mismatched record")
    return invocation


def _load_live_entries(
    ports: _Ports, scope: RunScope, attempt: AttemptRecord, invocation: ProviderInvocationRecord
) -> tuple[LiveActionEntry, ...]:
    if invocation.plan.live_actions == "NONE":
        return ()
    if ports.live_actions is None:
        raise RunProjectionIneligible("the live-action journal is not available")
    entries = ports.live_actions.get_live_actions_for_attempt(scope, attempt.attempt_id)
    if not isinstance(entries, tuple) or not all(isinstance(e, LiveActionEntry) for e in entries):
        raise StorageCorruptionError("live action history returned invalid rows")
    return entries


def _check_publication_complete(ports: _Ports, scope: RunScope, bundle: ExecutionBundle) -> None:
    key = TaskKey(project_id=scope.project_id, task_id=scope.task_id)
    head = ports.task_store.get_task(key)
    if head is None:
        raise RunProjectionIneligible("Task does not exist")
    if not isinstance(head, StoredTaskRecord) or head.key != key:
        raise StorageCorruptionError("Task store returned a mismatched Task head")
    if head.current_run != scope:
        raise RunProjectionIneligible("the Run is not the Task's selected Run")
    if head.task.state not in _PROJECTABLE_TASK_STATES:
        raise RunProjectionIneligible("Task state does not permit Run projection")
    declared = (*head.task.result_artifact_refs, *head.task.validation_artifact_refs)
    for artifact in bundle.artifacts:
        reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
        if reference not in declared:
            raise RunProjectionIneligible(
                "a Run artifact is not declared by the Task; re-invoke its publication first"
            )


def _derive(
    bundle: ExecutionBundle,
    invocation: ProviderInvocationRecord,
    live_entries: tuple[LiveActionEntry, ...] = (),
) -> ExecutionBundle:
    """Return the projection target for a bundle, or raise for unsettled or bad evidence."""
    receipt = invocation.receipt
    if receipt is None:
        raise _NeedsReconciliation
    response = receipt.response
    result = response.exchange.result
    _require_settled(result, response.actions)
    assert result is not None
    _require_consistent_effects(result, response.actions, invocation)
    attempt = bundle.attempts[0]
    bundle_actions = {item.intent.action_id: item for item in bundle.actions}
    _check_response_actions(result, response.actions, bundle_actions, invocation.plan, live_entries)
    _check_published_evidence(bundle, result, response.actions)
    _check_chronology(attempt, result)
    try:
        return _build_target(bundle, result, response.actions)
    except (ValidationError, ValueError) as error:
        raise RunProjectionInconsistentEvidence(
            "retained evidence cannot be projected into valid execution records"
        ) from error


def _require_settled(
    result: ProviderExecutionResult | None, actions: tuple[ActionRecord, ...]
) -> None:
    if result is None or result.outcome not in _STATE_FOR_OUTCOME:
        raise _NeedsReconciliation
    if result.process_terminated is not True or result.effects == "UNKNOWN":
        raise _NeedsReconciliation
    if any(item.outcome not in _SETTLED_ACTION_OUTCOMES for item in actions):
        raise _NeedsReconciliation
    if result.effects == "PARTIAL" and not any(item.outcome == "SUCCEEDED" for item in actions):
        raise _NeedsReconciliation


def _require_consistent_effects(
    result: ProviderExecutionResult,
    actions: tuple[ActionRecord, ...],
    invocation: ProviderInvocationRecord,
) -> None:
    succeeded = {item.intent.action_id for item in actions if item.outcome == "SUCCEEDED"}
    if result.effects == "NONE" and succeeded:
        raise RunProjectionInconsistentEvidence("effects NONE contradicts a SUCCEEDED action")
    if result.effects == "COMPLETE":
        planned = {item.action_id for item in invocation.plan.actions}
        if not planned <= succeeded:
            raise RunProjectionInconsistentEvidence(
                "effects COMPLETE without a SUCCEEDED record for every planned action"
            )


def _check_response_actions(
    result: ProviderExecutionResult,
    actions: tuple[ActionRecord, ...],
    bundle_actions: dict[str, ActionRecord],
    plan: ProviderInvocationPlan,
    live_entries: tuple[LiveActionEntry, ...],
) -> None:
    try:
        # Planned or journaled live intents of this invocation only, in journal order.
        validate_response_actions(plan, actions, live_entries)
    except ValueError as error:
        raise RunProjectionInconsistentEvidence(
            "a response action is neither planned nor journaled for this invocation"
        ) from error
    for record in actions:
        current = bundle_actions.get(record.intent.action_id)
        if current is None or current.intent != record.intent:
            raise RunProjectionInconsistentEvidence(
                "a response action is absent from the Run or has a different intent"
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
                raise RunProjectionInconsistentEvidence(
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
            raise RunProjectionIneligible("a provider-declared artifact is not published yet")
    for record in actions:
        for artifact_id in record.result_artifact_ids:
            found = records.get(artifact_id)
            if found is None or found.scope != bundle.run.scope:
                raise RunProjectionIneligible("an action result artifact is not published yet")


def _check_chronology(attempt: AttemptRecord, result: ProviderExecutionResult) -> None:
    if attempt.started_at is not None and attempt.started_at != result.started_at:
        raise RunProjectionInconsistentEvidence("Attempt started_at differs from the result")
    if result.started_at is not None and result.started_at < attempt.created_at:
        raise RunProjectionInconsistentEvidence("result started_at precedes the Attempt")
    finished = result.finished_at
    if finished is None or finished < attempt.created_at:
        raise RunProjectionInconsistentEvidence("result finished_at precedes the Attempt")
    if attempt.started_at is not None and finished < attempt.started_at:
        raise RunProjectionInconsistentEvidence("result finished_at precedes Attempt start")


def _build_target(
    bundle: ExecutionBundle,
    result: ProviderExecutionResult,
    responses: tuple[ActionRecord, ...],
) -> ExecutionBundle:
    finished = result.finished_at
    assert finished is not None
    data = bundle.model_dump(mode="python")
    by_id = {item.intent.action_id: item for item in responses}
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
        projected = ActionRecord.model_validate(merged)
        untouched = (
            current.outcome == "PLANNED"
            and current.dispatched_at is None
            and current.finished_at is None
            and not current.result_artifact_ids
        )
        if not untouched and projected != current:
            raise RunProjectionInconsistentEvidence(
                "an Action already holds facts that differ from the retained response"
            )
        projected_updates.append(projected.updated_at)
        actions.append(projected.model_dump(mode="python"))
    data["actions"] = actions

    attempt = dict(data["attempts"][0])
    attempt["outcome"] = result.outcome
    attempt["started_at"] = result.started_at
    attempt["finished_at"] = finished
    attempt["updated_at"] = max(bundle.attempts[0].updated_at, finished, *projected_updates)
    data["attempts"] = [attempt]

    state = _STATE_FOR_OUTCOME[result.outcome]
    step = dict(data["steps"][0])
    step["state"] = state
    step["finished_at"] = attempt["finished_at"]
    step["updated_at"] = max(bundle.steps[0].updated_at, attempt["updated_at"])
    data["steps"] = [step]

    run = dict(data["run"])
    run["state"] = state
    run["finished_at"] = step["finished_at"]
    run["updated_at"] = max(bundle.run.updated_at, step["updated_at"])
    data["run"] = run

    task = dict(data["task"])
    task["updated_at"] = max(bundle.task.updated_at, run["updated_at"])
    data["task"] = task
    return ExecutionBundle.model_validate(data)


_ATTEMPT_FIELDS = ("outcome", "started_at", "finished_at", "updated_at")
_ACTION_FIELDS = ("outcome", "dispatched_at", "finished_at", "result_artifact_ids", "updated_at")
_LEVEL_FIELDS = ("state", "finished_at", "updated_at")


def _verify_projection_diff(original: ExecutionBundle, updated: ExecutionBundle) -> None:
    before = original.model_dump(mode="python")
    after = updated.model_dump(mode="python")
    for data in (before, after):
        for field in _ATTEMPT_FIELDS:
            data["attempts"][0].pop(field)
        for item in data["actions"]:
            for field in _ACTION_FIELDS:
                item.pop(field)
        for field in _LEVEL_FIELDS:
            data["steps"][0].pop(field)
            data["run"].pop(field)
        data["task"].pop("updated_at")
    if before != after:
        raise RunProjectionError("Run projection changed fields outside the projected set")
    if updated.run.updated_at < original.run.updated_at:
        raise RunProjectionError("Run projection moved updated_at backwards")


def _write_id(scope: RunScope, expected_revision: int, target: ExecutionBundle) -> str:
    payload = {
        "encoding": _ENCODING,
        "scope": scope.model_dump(mode="json"),
        "expected_revision": expected_revision,
        "bundle": target.model_dump(mode="json"),
    }
    encoded = json.dumps(
        payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("ascii")
    digest = hashlib.sha256(encoded).digest()
    return f"pr.{base64.b32encode(digest).decode('ascii').rstrip('=').lower()}"


__all__ = [
    "RunProjectionConflict",
    "RunProjectionError",
    "RunProjectionIneligible",
    "RunProjectionInconsistentEvidence",
    "RunTerminalProjection",
    "is_settled_known_outcome",
    "is_terminal_projection_fixed_point",
    "project_terminal_run",
]
