"""Validated context for binding fixture intent claims to retained facts."""

from __future__ import annotations

import json
from types import TracebackType
from typing import Any, Literal

from pydantic import ValidationError

from agent_harness.control_plane.fixture_preparation import (
    FixturePreparationResult,
    FixtureTaskPreparer,
    PreparedFixtureTask,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.state.dispatch import (
    FixtureDispatchIntent,
    FixtureDispatchIntentStore,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.runtime_control_history import RuntimeControlHistoryObservation
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore


class FixtureDispatchBindingError(Exception):
    """Base error for validated fixture intent binding."""


class FixtureDispatchBindingInvalidInput(FixtureDispatchBindingError):
    """An invalid intent, fixture flag, or port was supplied."""


class FixtureDispatchBindingMissing(FixtureDispatchBindingError):
    """A required retained submission or control fact is absent."""


class FixtureDispatchBindingConflict(FixtureDispatchBindingError):
    """A retained claim disagrees with actual preparation or control facts."""


class BoundFixtureDispatchIntent:
    """Context-scoped view of one retained intent and its checked facts."""

    def __init__(
        self,
        binder: FixtureDispatchBinder,
        intent: StoredFixtureDispatchIntent,
        preparation: PreparedFixtureTask,
        observation: RuntimeControlHistoryObservation,
    ) -> None:
        self._binder = binder
        self._original = intent
        self._preparation = preparation
        self._observation = observation
        self._closed = False

    @property
    def original(self) -> StoredFixtureDispatchIntent:
        self._require_open()
        return self._original

    @property
    def preparation(self) -> PreparedFixtureTask:
        self._require_open()
        return self._preparation

    @property
    def control_observation(self) -> RuntimeControlHistoryObservation:
        self._require_open()
        return self._observation

    def validate(self) -> None:
        self._require_open()
        self._preparation.validate()
        current = self._binder._read_original(self._original.intent)
        if current != self._original:
            raise FixtureDispatchBindingConflict("retained dispatch intent changed")
        observation = self._binder._read_control(self._original.intent)
        if observation != self._observation:
            raise FixtureDispatchBindingConflict("historical Runtime control fact changed")

    def _require_open(self) -> None:
        if self._closed:
            raise FixtureDispatchBindingInvalidInput("binding handle is closed")

    def _close(self) -> None:
        self._closed = True


class _BindingContext:
    def __init__(
        self,
        binder: FixtureDispatchBinder,
        intent: object,
        fixture_test_only: object,
    ) -> None:
        self._binder = binder
        self._intent_value = intent
        self._fixture_test_only = fixture_test_only
        self._preparation_context: Any = None
        self._handle: BoundFixtureDispatchIntent | None = None
        self._entered = False

    def __enter__(self) -> BoundFixtureDispatchIntent:
        if self._entered:
            raise FixtureDispatchBindingInvalidInput("binding context cannot be re-entered")
        self._entered = True
        intent = _validate_intent(self._intent_value)
        if type(self._fixture_test_only) is not bool or self._fixture_test_only is not True:
            raise FixtureDispatchBindingInvalidInput("fixture_test_only must be true")
        if self._binder._control.mode != "FIXTURE_DISPATCH":
            raise FixtureDispatchBindingConflict("control store mode is not fixture dispatch")

        existing = self._binder._read_original(intent)
        observation = self._binder._read_control(intent)
        self._preparation_context = self._binder._preparer.prepare(
            intent.submission_receipt.submission_id
        )
        preparation: PreparedFixtureTask | None = None
        try:
            preparation = self._preparation_context.__enter__()
            self._binder._validate_preparation(preparation, intent)
            retained = self._binder._intents.register(intent)
            retained_normalized = _validate_stored(retained)
            if retained_normalized.intent != intent:
                raise FixtureDispatchBindingConflict("registered dispatch intent does not match")
            if existing is not None and retained_normalized != existing:
                raise FixtureDispatchBindingConflict("registered dispatch intent changed")
            if existing is None:
                original = retained_normalized
            else:
                original = existing
            self._binder._validate_preparation(preparation, intent)
            observation = self._binder._read_control(intent)
            self._handle = BoundFixtureDispatchIntent(
                self._binder, original, preparation, observation
            )
            return self._handle
        except BaseException as error:
            self._release(type(error), error, error.__traceback__, primary=error)
            raise

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        if self._handle is not None:
            self._handle._close()
        self._release(exc_type, exc, traceback, primary=exc)
        return False

    def _release(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
        *,
        primary: BaseException | None,
    ) -> None:
        context = self._preparation_context
        self._preparation_context = None
        if context is None:
            return
        try:
            context.__exit__(exc_type, exc, traceback)
        except BaseException as cleanup_error:
            if primary is None:
                raise
            primary.add_note("fixture preparation lease release also failed")
            raise primary from cleanup_error


class FixtureDispatchBinder:
    """Bind an intent to actual preparation and historical control facts."""

    def __init__(
        self,
        preparer: FixtureTaskPreparer,
        control: SQLiteRuntimeControlStore,
        intents: FixtureDispatchIntentStore,
    ) -> None:
        if not isinstance(preparer, FixtureTaskPreparer):
            raise FixtureDispatchBindingInvalidInput("preparer is invalid")
        if not isinstance(control, SQLiteRuntimeControlStore):
            raise FixtureDispatchBindingInvalidInput("control store is invalid")
        if intents is None:
            raise FixtureDispatchBindingInvalidInput("intent store is invalid")
        self._preparer = preparer
        self._control = control
        self._intents = intents

    def bind(self, intent: object, *, fixture_test_only: object = False) -> _BindingContext:
        return _BindingContext(self, intent, fixture_test_only)

    def _read_original(self, intent: FixtureDispatchIntent) -> StoredFixtureDispatchIntent | None:
        by_id = self._intents.get_intent(intent.intent_id)
        by_submission = self._intents.get_submission_intent(intent.submission_receipt.submission_id)
        normalized_id = None if by_id is None else _validate_stored(by_id)
        normalized_submission = None if by_submission is None else _validate_stored(by_submission)
        if (normalized_id is None) != (normalized_submission is None):
            raise FixtureDispatchBindingConflict("retained intent indexes disagree")
        if normalized_id is None:
            return None
        if normalized_id != normalized_submission:
            raise FixtureDispatchBindingConflict("retained intent indexes disagree")
        if normalized_id.intent != intent:
            raise FixtureDispatchBindingConflict("retained intent does not match input")
        return normalized_id

    def _read_control(self, intent: FixtureDispatchIntent) -> RuntimeControlHistoryObservation:
        observation = self._control.get_history_at(
            intent.control_revision,
            owner_generation=intent.owner_identity.generation,
            command_id=intent.start_command_id,
        )
        if observation is None:
            raise FixtureDispatchBindingMissing("historical Runtime control fact is missing")
        normalized = _validate_observation(observation)
        if (
            normalized.runtime_id != intent.owner_identity.runtime_id
            or normalized.revision != intent.control_revision
            or normalized.owner_generation != intent.owner_identity.generation
            or normalized.command_id != intent.start_command_id
        ):
            raise FixtureDispatchBindingConflict("historical Runtime control identity disagrees")
        owner = normalized.owner
        if owner is None:
            raise FixtureDispatchBindingMissing("historical Runtime owner fact is missing")
        if owner.record.identity != intent.owner_identity or owner.record.state != "RUNNING":
            raise FixtureDispatchBindingConflict("historical Runtime owner fact disagrees")
        command = normalized.command
        if command is None:
            raise FixtureDispatchBindingMissing("historical START command fact is missing")
        record = command.record
        if (
            record.command.command_id != intent.start_command_id
            or record.command.runtime_id != intent.owner_identity.runtime_id
            or record.command.operation != "START"
            or record.command.target_generation + 1 != intent.owner_identity.generation
            or record.outcome != "SUCCEEDED"
            or record.runtime_state != "RUNNING"
            or record.acknowledged_by != intent.owner_identity
        ):
            raise FixtureDispatchBindingConflict("historical START command fact disagrees")
        return normalized

    def _validate_preparation(self, preparation: object, intent: FixtureDispatchIntent) -> None:
        if not isinstance(preparation, PreparedFixtureTask):
            raise FixtureDispatchBindingConflict("preparation handle is malformed")
        preparation.validate()
        result = _validate_preparation_result(preparation.result)
        spec = _validate_spec(preparation.spec)
        scope = intent.submission_receipt.scope
        if (
            result.receipt != intent.submission_receipt
            or result.spec_sha256 != intent.spec_sha256
            or result.history_sha256 != intent.history_sha256
            or result.prepared_project_revision != intent.prepared_project_revision
            or result.snapshot_id != intent.snapshot_id
            or result.relative_task_root != intent.relative_task_root
            or result.status != "CONFIGURATION_PREPARED"
            or spec.digest != intent.spec_sha256
            or spec.scope.project_id != scope.project_id
            or spec.project.config_revision != intent.prepared_project_revision
            or spec.scope.task_id != scope.task_id
            or spec.scope.run_id != scope.run_id
        ):
            raise FixtureDispatchBindingConflict("prepared fixture context does not match intent")


def _validate_intent(value: object) -> FixtureDispatchIntent:
    if not isinstance(value, FixtureDispatchIntent):
        raise FixtureDispatchBindingInvalidInput("dispatch intent is invalid")
    try:
        data = value.model_dump(mode="python", warnings=False)
        strict = FixtureDispatchIntent.model_validate(data, strict=True)
        encoded = json.dumps(
            strict.model_dump(mode="json", warnings=False),
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return FixtureDispatchIntent.model_validate_json(encoded)
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureDispatchBindingInvalidInput("dispatch intent is invalid") from error


def _validate_stored(value: object) -> StoredFixtureDispatchIntent:
    if not isinstance(value, StoredFixtureDispatchIntent):
        raise FixtureDispatchBindingConflict("retained dispatch intent is malformed")
    try:
        return StoredFixtureDispatchIntent.model_validate_json(
            value.model_dump_json(warnings=False)
        )
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureDispatchBindingConflict("retained dispatch intent is malformed") from error


def _validate_observation(value: object) -> RuntimeControlHistoryObservation:
    if not isinstance(value, RuntimeControlHistoryObservation):
        raise FixtureDispatchBindingConflict("historical Runtime control fact is malformed")
    try:
        return RuntimeControlHistoryObservation.model_validate_json(
            value.model_dump_json(warnings=False)
        )
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureDispatchBindingConflict(
            "historical Runtime control fact is malformed"
        ) from error


def _validate_preparation_result(value: object) -> FixturePreparationResult:
    if not isinstance(value, FixturePreparationResult):
        raise FixtureDispatchBindingConflict("prepared fixture result is malformed")
    try:
        return FixturePreparationResult.model_validate_json(value.model_dump_json(warnings=False))
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureDispatchBindingConflict("prepared fixture result is malformed") from error


def _validate_spec(value: object) -> FixtureTaskSpec:
    if not isinstance(value, FixtureTaskSpec):
        raise FixtureDispatchBindingConflict("prepared fixture spec is malformed")
    try:
        return FixtureTaskSpec.model_validate_json(value.model_dump_json(warnings=False))
    except (ValidationError, TypeError, ValueError) as error:
        raise FixtureDispatchBindingConflict("prepared fixture spec is malformed") from error


__all__ = [
    "BoundFixtureDispatchIntent",
    "FixtureDispatchBinder",
    "FixtureDispatchBindingConflict",
    "FixtureDispatchBindingError",
    "FixtureDispatchBindingInvalidInput",
    "FixtureDispatchBindingMissing",
]
