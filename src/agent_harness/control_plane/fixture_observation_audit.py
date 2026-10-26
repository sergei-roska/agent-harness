"""Read-only audit of retained fixture dispatch observations."""

from __future__ import annotations

import warnings
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from agent_harness.contracts.common import ContractModel, OpaqueId
from agent_harness.control_plane.fixture_dispatch_binding import BoundFixtureDispatchIntent
from agent_harness.control_plane.fixture_preparation import FixturePreparationResult
from agent_harness.core.fixture_task import FixtureTaskSpec
from agent_harness.state.dispatch import StoredFixtureDispatchIntent
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureDispatchObservationReceipt,
    FixtureDispatchObservationStore,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.execution import ExecutionRunHistory, ExecutionWriteReceipt
from agent_harness.state.invocations import ProviderInvocationHistory, ProviderInvocationRecord
from agent_harness.state.runtime_control_history import RuntimeControlHistoryObservation
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
from agent_harness.state.tasks import (
    TaskKey,
    TaskWriteReceipt,
    immutable_task_inputs,
)

_Revision = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]
_Status = Literal["CLOSED", "WAITING_RECONCILIATION", "CANCELLED_BEFORE_DISPATCH", "BUSY"]
_Support = Literal["JOURNAL_CLOSURE", "SCOPED_REVISIONS", "CALLER_REPORT_ONLY"]
_TaskState = Literal["COMPLETED", "FAILED", "CANCELLED"]
_OPAQUE_ID = TypeAdapter(OpaqueId)


class FixtureObservationAudit(ContractModel):
    """Support classification for one immutable caller report."""

    observation_receipt: FixtureDispatchObservationReceipt
    claimed_status: _Status
    support: _Support
    task_storage_revision: _Revision | None = None
    run_storage_revision: _Revision | None = None
    closure_run_storage_revision: _Revision | None = None
    task_state: _TaskState | None = None

    @model_validator(mode="after")
    def validate_support_shape(self) -> FixtureObservationAudit:
        if self.claimed_status == "BUSY":
            if (
                self.support != "CALLER_REPORT_ONLY"
                or self.task_storage_revision is not None
                or self.run_storage_revision is not None
                or self.closure_run_storage_revision is not None
                or self.task_state is not None
            ):
                raise ValueError("BUSY audit has an invalid support shape")
        elif self.claimed_status == "CLOSED":
            if (
                self.support != "JOURNAL_CLOSURE"
                or self.task_storage_revision is None
                or self.run_storage_revision is None
                or self.closure_run_storage_revision is None
                or self.task_state is None
                or self.closure_run_storage_revision > self.run_storage_revision
            ):
                raise ValueError("CLOSED audit has an invalid support shape")
        elif (
            self.support != "SCOPED_REVISIONS"
            or self.task_storage_revision is None
            or self.run_storage_revision is None
            or self.closure_run_storage_revision is not None
            or self.task_state is not None
        ):
            raise ValueError("transient audit has an invalid support shape")
        return self


class FixtureObservationAuditError(Exception):
    """Base error for fixture observation audit refusal."""


class FixtureObservationAuditInvalidInput(FixtureObservationAuditError):
    """A required gate or supplied port is invalid."""


class FixtureObservationAuditMissing(FixtureObservationAuditError):
    """An exact retained fact is missing."""


class FixtureObservationAuditConflict(FixtureObservationAuditError):
    """Retained facts are malformed or incompatible."""


def audit_fixture_dispatch_observation(
    bound: BoundFixtureDispatchIntent,
    observation_id: str,
    *,
    observations: FixtureDispatchObservationStore,
    control: SQLiteRuntimeControlStore,
    tasks: SQLiteTaskStore | None = None,
    runs: ExecutionRunHistory | None = None,
    invocations: ProviderInvocationHistory | None = None,
    fixture_test_only: bool = False,
) -> FixtureObservationAudit:
    """Audit one retained caller report against exact selected revisions."""
    _validate_inputs(
        bound, observation_id, observations, control, tasks, runs, invocations, fixture_test_only
    )
    if control.mode != "FIXTURE_DISPATCH":
        raise FixtureObservationAuditConflict("control store mode is incompatible")

    bound.validate()
    original = _normalized(bound.original, StoredFixtureDispatchIntent, "bound intent")
    prepared = _normalized(bound.preparation.result, FixturePreparationResult, "preparation result")
    spec = _normalized(bound.preparation.spec, FixtureTaskSpec, "prepared spec")
    intent = original.intent
    if (
        prepared.receipt != intent.submission_receipt
        or prepared.spec_sha256 != intent.spec_sha256
        or prepared.history_sha256 != intent.history_sha256
        or prepared.prepared_project_revision != intent.prepared_project_revision
        or prepared.snapshot_id != intent.snapshot_id
        or prepared.relative_task_root != intent.relative_task_root
        or spec.digest != intent.spec_sha256
        or spec.scope != intent.submission_receipt.scope
        or spec.project.config_revision != intent.prepared_project_revision
        or spec.snapshot.snapshot_id != intent.snapshot_id
    ):
        raise FixtureObservationAuditConflict("prepared fixture context is incompatible")
    stored = _read_observation(observations, observation_id)
    observation = stored.observation
    if (
        stored.receipt.observation_id != observation_id
        or stored.receipt.runtime_id != original.receipt.runtime_id
        or observation.observation_id != observation_id
        or observation.original != original
        or observation.observer_identity.runtime_id != original.receipt.runtime_id
        or observation.runner_observation.spec_digest != spec.digest
    ):
        raise FixtureObservationAuditConflict("retained observation does not match bound intent")

    _verify_observer(control, observation)
    claim = observation.runner_observation
    if claim.status == "BUSY":
        bound.validate()
        return FixtureObservationAudit(
            observation_receipt=stored.receipt,
            claimed_status="BUSY",
            support="CALLER_REPORT_ONLY",
        )

    if tasks is None or runs is None or invocations is None:
        raise FixtureObservationAuditInvalidInput("execution audit ports are required")
    task_revision = _required(claim.task_storage_revision)
    run_revision = _required(claim.run_storage_revision)
    task_key = TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
    task_cache: dict[int, TaskWriteReceipt] = {}
    run_cache: dict[int, ExecutionWriteReceipt] = {}

    def read_task(revision: int) -> TaskWriteReceipt:
        if revision not in task_cache:
            raw = tasks.get_task_revision(task_key, revision)
            if raw is None:
                raise FixtureObservationAuditMissing("exact Task revision is missing")
            receipt = _normalized(raw, TaskWriteReceipt, "Task receipt")
            if receipt.stored.storage_revision != revision or receipt.stored.key != task_key:
                raise FixtureObservationAuditConflict("Task receipt identity is incompatible")
            task_cache[revision] = receipt
        return task_cache[revision]

    def read_run(revision: int) -> ExecutionWriteReceipt:
        if revision not in run_cache:
            raw = runs.get_run_revision(spec.run.run.scope, revision)
            if raw is None:
                raise FixtureObservationAuditMissing("exact Run revision is missing")
            receipt = _normalized(raw, ExecutionWriteReceipt, "Run receipt")
            if (
                receipt.stored.storage_revision != revision
                or receipt.stored.scope != spec.run.run.scope
                or receipt.stored.bundle.run.scope != spec.run.run.scope
            ):
                raise FixtureObservationAuditConflict("Run receipt identity is incompatible")
            _validate_bundle(receipt.stored.bundle, spec)
            run_cache[revision] = receipt
        return run_cache[revision]

    initial_task = read_task(1).stored
    if (
        initial_task.task != spec.task
        or initial_task.current_run is not None
        or initial_task.closure is not None
        or initial_task.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
    ):
        raise FixtureObservationAuditConflict("initial Task revision is incompatible")
    initial_run = read_run(1).stored.bundle
    if initial_run != spec.run:
        raise FixtureObservationAuditConflict("initial Run revision is incompatible")

    claimed_task = read_task(task_revision).stored
    if (
        immutable_task_inputs(claimed_task.task) != immutable_task_inputs(spec.task)
        or claimed_task.evaluation_plan_sha256 != spec.evaluation_plan.plan_sha256
        or claimed_task.current_run != spec.run.run.scope
    ):
        raise FixtureObservationAuditConflict("claimed Task revision is incompatible")

    raw_invocation = invocations.get_invocation_for_attempt(
        spec.run.run.scope, spec.run.attempts[0].attempt_id
    )
    if raw_invocation is None:
        raise FixtureObservationAuditMissing("retained invocation is missing")
    invocation = _normalized(raw_invocation, ProviderInvocationRecord, "invocation")
    if (
        invocation.key.scope != spec.run.run.scope
        or invocation.key.attempt_id != spec.run.attempts[0].attempt_id
        or invocation.plan != spec.invocation_plan
    ):
        raise FixtureObservationAuditConflict("retained invocation is incompatible")

    claimed_run = read_run(run_revision).stored.bundle
    if claimed_run.snapshot != spec.snapshot:
        raise FixtureObservationAuditConflict("claimed Run snapshot is incompatible")

    if claim.status != "CLOSED":
        bound.validate()
        return FixtureObservationAudit(
            observation_receipt=stored.receipt,
            claimed_status=claim.status,
            support="SCOPED_REVISIONS",
            task_storage_revision=task_revision,
            run_storage_revision=run_revision,
        )

    if (
        claimed_task.task.state != claim.task_state
        or claim.task_state not in ("COMPLETED", "FAILED", "CANCELLED")
        or claimed_task.closure is None
        or claimed_task.current_run is None
    ):
        raise FixtureObservationAuditConflict("claimed Task closure is incompatible")
    closure = claimed_task.closure
    if closure.run_storage_revision > run_revision:
        raise FixtureObservationAuditConflict("claimed Run revision predates Task closure")
    closure_bundle = read_run(closure.run_storage_revision).stored.bundle
    if (
        closure_bundle.run.state != closure.run_state
        or closure.attempt_id != spec.run.attempts[0].attempt_id
        or len(closure_bundle.attempts) != 1
        or closure_bundle.attempts[0].attempt_id != closure.attempt_id
        or invocation.phase != "RECEIVED"
        or invocation.receipt is None
        or invocation.receipt.fingerprint != closure.invocation_fingerprint
    ):
        raise FixtureObservationAuditConflict("Task closure facts are incompatible")
    bound.validate()
    return FixtureObservationAudit(
        observation_receipt=stored.receipt,
        claimed_status="CLOSED",
        support="JOURNAL_CLOSURE",
        task_storage_revision=task_revision,
        run_storage_revision=run_revision,
        closure_run_storage_revision=closure.run_storage_revision,
        task_state=claim.task_state,
    )


def _validate_inputs(
    bound: object,
    observation_id: object,
    observations: object,
    control: object,
    tasks: object,
    runs: object,
    invocations: object,
    fixture_test_only: object,
) -> None:
    if type(fixture_test_only) is not bool or fixture_test_only is not True:
        raise FixtureObservationAuditInvalidInput("fixture_test_only must be true")
    if not isinstance(bound, BoundFixtureDispatchIntent):
        raise FixtureObservationAuditInvalidInput("bound intent is invalid")
    try:
        _OPAQUE_ID.validate_python(observation_id, strict=True)
    except (ValidationError, ValueError, TypeError) as error:
        raise FixtureObservationAuditInvalidInput("observation_id is invalid") from error
    if not isinstance(control, SQLiteRuntimeControlStore):
        raise FixtureObservationAuditInvalidInput("control store is invalid")
    if not callable(getattr(observations, "get_observation", None)):
        raise FixtureObservationAuditInvalidInput("observation store is invalid")
    if tasks is not None and (
        not isinstance(tasks, SQLiteTaskStore)
        or not callable(getattr(tasks, "get_task_revision", None))
    ):
        raise FixtureObservationAuditInvalidInput("Task store is invalid")
    if runs is not None and not callable(getattr(runs, "get_run_revision", None)):
        raise FixtureObservationAuditInvalidInput("Run history is invalid")
    if invocations is not None and not callable(
        getattr(invocations, "get_invocation_for_attempt", None)
    ):
        raise FixtureObservationAuditInvalidInput("invocation history is invalid")


def _verify_observer(
    control: SQLiteRuntimeControlStore, observation: FixtureDispatchObservation
) -> None:
    raw = control.get_history_at(
        observation.control_revision,
        owner_generation=observation.observer_identity.generation,
        command_id=observation.start_command_id,
    )
    if raw is None:
        raise FixtureObservationAuditMissing("historical observer control fact is missing")
    history = _normalized(raw, RuntimeControlHistoryObservation, "historical observer fact")
    owner = history.owner
    command = history.command
    if owner is None or command is None:
        raise FixtureObservationAuditMissing("historical observer control fact is incomplete")
    owner_record = owner.record
    command_record = command.record
    intent = observation.original.intent
    if (
        history.runtime_id != intent.owner_identity.runtime_id
        or history.revision != observation.control_revision
        or history.owner_generation != observation.observer_identity.generation
        or history.command_id != observation.start_command_id
        or owner_record.identity != observation.observer_identity
        or owner_record.state
        not in {"RUNNING", "STOPPING", "RECOVERY_REQUIRED", "STOPPED", "FAILED"}
        or command_record.command.command_id != observation.start_command_id
        or command_record.command.runtime_id != intent.owner_identity.runtime_id
        or command_record.command.operation != "START"
        or command_record.command.target_generation + 1 != observation.observer_identity.generation
        or command_record.outcome != "SUCCEEDED"
        or command_record.runtime_state != "RUNNING"
        or command_record.acknowledged_by != observation.observer_identity
    ):
        raise FixtureObservationAuditConflict("historical observer identity is incompatible")


def _validate_bundle(bundle: object, spec: FixtureTaskSpec) -> None:
    from agent_harness.contracts import ExecutionBundle

    normalized = _normalized(bundle, ExecutionBundle, "Run bundle")
    if (
        immutable_task_inputs(normalized.task) != immutable_task_inputs(spec.task)
        or normalized.snapshot != spec.snapshot
        or len(normalized.steps) != 1
        or len(normalized.attempts) != 1
    ):
        raise FixtureObservationAuditConflict("Run bundle pins are incompatible")
    expected_run = spec.run.run
    actual_run = normalized.run
    expected_step = spec.run.steps[0]
    actual_step = normalized.steps[0]
    expected_attempt = spec.run.attempts[0]
    actual_attempt = normalized.attempts[0]
    if (
        (actual_run.scope, actual_run.snapshot_id, actual_run.created_at)
        != (expected_run.scope, expected_run.snapshot_id, expected_run.created_at)
        or (
            actual_step.step_id,
            actual_step.scope,
            actual_step.description,
            actual_step.agent_id,
            actual_step.created_at,
        )
        != (
            expected_step.step_id,
            expected_step.scope,
            expected_step.description,
            expected_step.agent_id,
            expected_step.created_at,
        )
        or (
            actual_attempt.attempt_id,
            actual_attempt.scope,
            actual_attempt.step_id,
            actual_attempt.agent_id,
            actual_attempt.provider_id,
            actual_attempt.profile_id,
            actual_attempt.attempt_number,
            actual_attempt.created_at,
        )
        != (
            expected_attempt.attempt_id,
            expected_attempt.scope,
            expected_attempt.step_id,
            expected_attempt.agent_id,
            expected_attempt.provider_id,
            expected_attempt.profile_id,
            expected_attempt.attempt_number,
            expected_attempt.created_at,
        )
    ):
        raise FixtureObservationAuditConflict("Run bundle identity pins are incompatible")


def _read_observation(
    observations: FixtureDispatchObservationStore, observation_id: str
) -> StoredFixtureDispatchObservation:
    raw = observations.get_observation(observation_id)
    if raw is None:
        raise FixtureObservationAuditMissing("retained observation is missing")
    return _normalized(raw, StoredFixtureDispatchObservation, "retained observation")


def _required(value: int | None) -> int:
    if value is None:
        raise FixtureObservationAuditConflict("observation revision is missing")
    return value


def _normalized[Model: ContractModel](value: object, model: type[Model], label: str) -> Model:
    if not isinstance(value, model):
        raise FixtureObservationAuditConflict(f"{label} is malformed")
    try:
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            normalized = model.model_validate_json(value.model_dump_json(warnings="error"))
        if captured:
            raise ValueError("model reingestion emitted a warning")
        return normalized
    except (ValidationError, TypeError, ValueError, AttributeError, OverflowError) as error:
        raise FixtureObservationAuditConflict(f"{label} is malformed") from error


__all__ = [
    "FixtureObservationAudit",
    "FixtureObservationAuditConflict",
    "FixtureObservationAuditError",
    "FixtureObservationAuditInvalidInput",
    "FixtureObservationAuditMissing",
    "audit_fixture_dispatch_observation",
]
