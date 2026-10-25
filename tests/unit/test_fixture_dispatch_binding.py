from __future__ import annotations

import multiprocessing
import os
import warnings
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_fixture_preparation import _seed_source, _spec, _submit

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
)
from agent_harness.control_plane import fixture_preparation, fixture_submissions
from agent_harness.control_plane.fixture_dispatch_binding import (
    BoundFixtureDispatchIntent,
    FixtureDispatchBinder,
    FixtureDispatchBindingConflict,
    FixtureDispatchBindingInvalidInput,
    FixtureDispatchBindingMissing,
)
from agent_harness.control_plane.fixture_preparation import FixtureTaskPreparer
from agent_harness.runtime.local import LocalOwnerUnavailable
from agent_harness.state.dispatch import (
    DispatchIntentConflict,
    FixtureDispatchIntent,
    StoredFixtureDispatchIntent,
)
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RegisterCommand,
    RuntimeControlCommandRevision,
    RuntimeControlWriteRequest,
)
from agent_harness.state.runtime_control_history import RuntimeControlHistoryObservation
from agent_harness.state.sqlite_dispatch_intents import SQLiteFixtureDispatchIntentStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore

NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)


def _control(
    path: Path, *, mode: str = "FIXTURE_DISPATCH"
) -> tuple[SQLiteRuntimeControlStore, RuntimeOwnerIdentity, int]:
    store = SQLiteRuntimeControlStore(path, "runtime.prepare", mode=mode, clock=lambda: NOW)
    command = RuntimeCommand(
        command_id="command.start",
        runtime_id="runtime.prepare",
        actor_ref="actor.prepare",
        operation="START",
        target_generation=0,
        requested_at=NOW,
        deadline=NOW + timedelta(minutes=1),
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.start.register",
            runtime_id="runtime.prepare",
            expected_revision=0,
            operation=RegisterCommand(command=command),
        )
    )
    identity = RuntimeOwnerIdentity(
        runtime_id="runtime.prepare", generation=1, owner_token="e" * 64
    )
    process = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=41, start_time_ticks=8
    )
    store.apply(
        RuntimeControlWriteRequest(
            write_id="write.start.claim",
            runtime_id="runtime.prepare",
            expected_revision=1,
            operation=ClaimStart(
                command_id="command.start", owner_identity=identity, process_identity=process
            ),
        )
    )
    ready = store.apply(
        RuntimeControlWriteRequest(
            write_id="write.start.ready",
            runtime_id="runtime.prepare",
            expected_revision=2,
            operation=Ready(command_id="command.start", owner_identity=identity),
        )
    )
    return store, identity, ready.revision


def _system(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    revision: int = 1,
    mode: str = "FIXTURE_DISPATCH",
) -> tuple[FixtureDispatchBinder, FixtureDispatchIntent, SQLiteFixtureDispatchIntentStore]:
    root.mkdir(mode=0o700)
    monkeypatch.setattr(fixture_submissions, "_utc_now", lambda: NOW)
    monkeypatch.setattr(fixture_preparation, "_utc_now", lambda: NOW)
    spec = _spec(revision)
    source = _seed_source(root.parent / "source.sqlite", spec)
    submission_id = f"submission.bind{revision}"
    _submit(root, source, spec, submission_id)
    preparer = FixtureTaskPreparer(root, "runtime.prepare", source)
    control, identity, control_revision = _control(root / "control.sqlite", mode=mode)
    intents = SQLiteFixtureDispatchIntentStore(
        root / "intents.sqlite", "runtime.prepare", clock=lambda: NOW
    )
    with preparer.prepare(submission_id) as prepared:
        result = prepared.result
    intent = FixtureDispatchIntent(
        test_only=True,
        intent_id=f"intent.bind{revision}",
        submission_receipt=_stored_submission(root, source, spec, submission_id).receipt,
        owner_identity=identity,
        control_revision=control_revision,
        start_command_id="command.start",
        requested_at=datetime(2026, 10, 25, 8, tzinfo=UTC),
        spec_sha256=result.spec_sha256,
        history_sha256=result.history_sha256,
        prepared_project_revision=revision,
        snapshot_id=result.snapshot_id,
        relative_task_root=result.relative_task_root,
    )
    return FixtureDispatchBinder(preparer, control, intents), intent, intents


def _stored_submission(root: Path, source: Any, spec: Any, submission_id: str) -> Any:
    from agent_harness.control_plane.fixture_submissions import FixtureSubmissionService

    return FixtureSubmissionService(root, "runtime.prepare", source).get_submission(submission_id)


def _crash_during_registration(
    binder: FixtureDispatchBinder, intent: FixtureDispatchIntent, phase: str
) -> None:
    register = binder._intents.register

    def exit_at_boundary(value: FixtureDispatchIntent) -> Any:
        if phase == "before":
            os._exit(71)
        stored = register(value)
        os._exit(72)
        return stored

    setattr(binder._intents, "register", exit_at_boundary)
    with binder.bind(intent, fixture_test_only=True):
        pass


def _contend_for_same_task(
    binder: FixtureDispatchBinder, intent: FixtureDispatchIntent, outcomes: Any
) -> None:
    try:
        with binder.bind(intent, fixture_test_only=True):
            outcomes.put("entered")
    except Exception as error:
        outcomes.put(type(error).__name__)


def test_bind_validates_real_preparation_and_retains_original_with_child_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch, revision=2)
    with binder.bind(intent, fixture_test_only=True) as bound:
        assert isinstance(bound, BoundFixtureDispatchIntent)
        assert bound.original.intent == intent
        assert bound.original.receipt.sequence == 1
        assert bound.preparation.result.prepared_project_revision == 2
        assert bound.control_observation.revision == intent.control_revision
        bound.validate()
        for name in (
            "tasks.sqlite",
            "execution.sqlite",
            "invocations.sqlite",
            "graph.sqlite",
            "artifacts.sqlite",
            "task_graph.sqlite",
        ):
            assert not (bound.preparation.state_directory / name).exists()
        # The preparation context has released its runner lock before this body.
        from agent_harness.core.offline_run import _root_lock

        with _root_lock(bound.preparation.state_directory, ".agent-harness-fixture-task.lock"):
            bound.validate()
    with pytest.raises(FixtureDispatchBindingInvalidInput, match="handle is closed"):
        _ = bound.original
    with pytest.raises(FixtureDispatchBindingInvalidInput, match="handle is closed"):
        bound.validate()
    assert intents.get_intent(intent.intent_id) == intents.get_submission_intent(
        intent.submission_receipt.submission_id
    )


def test_exact_reentry_preserves_original_intent_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as first:
        original = first.original
    intents._clock = lambda: pytest.fail("exact intent replay sampled the clock")
    with binder.bind(intent, fixture_test_only=True) as second:
        assert second.original == original
        assert second.original.receipt == original.receipt
    assert intents.get_intent(intent.intent_id) == original


def test_old_original_remains_bindable_after_stop_and_new_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    control = binder._control
    owner = intent.owner_identity
    for request in (
        RuntimeControlWriteRequest(
            write_id="write.stop.register",
            runtime_id="runtime.prepare",
            expected_revision=3,
            operation=RegisterCommand(
                command=RuntimeCommand(
                    command_id="command.stop",
                    runtime_id="runtime.prepare",
                    actor_ref="actor.prepare",
                    operation="STOP",
                    target_generation=1,
                    requested_at=NOW,
                    deadline=NOW + timedelta(minutes=1),
                )
            ),
        ),
        RuntimeControlWriteRequest(
            write_id="write.stop.begin",
            runtime_id="runtime.prepare",
            expected_revision=4,
            operation=BeginStop(command_id="command.stop", owner_identity=owner),
        ),
        RuntimeControlWriteRequest(
            write_id="write.stop.confirm",
            runtime_id="runtime.prepare",
            expected_revision=5,
            operation=ConfirmStop(command_id="command.stop", owner_identity=owner),
        ),
        RuntimeControlWriteRequest(
            write_id="write.start2.register",
            runtime_id="runtime.prepare",
            expected_revision=6,
            operation=RegisterCommand(
                command=RuntimeCommand(
                    command_id="command.start2",
                    runtime_id="runtime.prepare",
                    actor_ref="actor.prepare",
                    operation="START",
                    target_generation=1,
                    requested_at=NOW,
                    deadline=NOW + timedelta(minutes=1),
                )
            ),
        ),
    ):
        control.apply(request)
    owner2 = RuntimeOwnerIdentity(runtime_id="runtime.prepare", generation=2, owner_token="f" * 64)
    process2 = LocalProcessIdentity(
        boot_id="01234567-89ab-cdef-0123-456789abcdef", pid=42, start_time_ticks=9
    )
    control.apply(
        RuntimeControlWriteRequest(
            write_id="write.start2.claim",
            runtime_id="runtime.prepare",
            expected_revision=7,
            operation=ClaimStart(
                command_id="command.start2", owner_identity=owner2, process_identity=process2
            ),
        )
    )
    control.apply(
        RuntimeControlWriteRequest(
            write_id="write.start2.ready",
            runtime_id="runtime.prepare",
            expected_revision=8,
            operation=Ready(command_id="command.start2", owner_identity=owner2),
        )
    )

    with binder.bind(intent, fixture_test_only=True) as bound:
        assert bound.control_observation.revision == intent.control_revision
        assert bound.control_observation.owner is not None
        assert bound.control_observation.owner.record.identity == intent.owner_identity
        assert bound.control_observation.owner.record.state == "RUNNING"


def test_changed_original_claim_and_scope_conflict_before_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    with binder.bind(intent, fixture_test_only=True):
        pass
    binder._preparer.prepare = lambda *args: pytest.fail("preparation started")  # type: ignore[method-assign]
    changed_digest = intent.model_copy(update={"history_sha256": "9" * 64})
    with pytest.raises(FixtureDispatchBindingConflict, match="does not match input"):
        with binder.bind(changed_digest, fixture_test_only=True):
            pytest.fail("changed intent entered")
    changed_scope = intent.model_copy(
        update={
            "submission_receipt": intent.submission_receipt.model_copy(
                update={
                    "scope": intent.submission_receipt.scope.model_copy(
                        update={"run_id": "run.other"}
                    )
                }
            )
        }
    )
    with pytest.raises(FixtureDispatchBindingConflict):
        with binder.bind(changed_scope, fixture_test_only=True):
            pytest.fail("changed scope entered")


def test_claimed_preparation_digest_must_match_real_spec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    invented = intent.model_copy(update={"history_sha256": "8" * 64})
    with pytest.raises(FixtureDispatchBindingConflict, match="prepared fixture context"):
        with binder.bind(invented, fixture_test_only=True):
            pytest.fail("invented preparation claim entered")
    assert intents.get_intent(invented.intent_id) is None


def test_invented_owner_token_cannot_match_historical_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    invented = intent.model_copy(
        update={
            "owner_identity": intent.owner_identity.model_copy(update={"owner_token": "f" * 64})
        }
    )
    with pytest.raises(FixtureDispatchBindingConflict, match="owner fact disagrees"):
        with binder.bind(invented, fixture_test_only=True):
            pytest.fail("invented owner claim entered")
    assert intents.get_intent(intent.intent_id) is None


def test_missing_history_and_incompatible_start_are_distinct_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    control = binder._control
    actual = control.get_history_at(
        intent.control_revision,
        owner_generation=intent.owner_identity.generation,
        command_id=intent.start_command_id,
    )
    assert actual is not None and actual.command is not None
    binder._control.get_history_at = lambda *args, **kwargs: None  # type: ignore[method-assign]
    with pytest.raises(FixtureDispatchBindingMissing, match="historical Runtime control fact"):
        with binder.bind(intent, fixture_test_only=True):
            pytest.fail("missing history entered")

    invalid_record = RuntimeCommandRecord(
        command=actual.command.record.command,
        outcome="PENDING",
    )
    invalid_observation = actual.model_copy(
        update={
            "command": RuntimeControlCommandRevision(
                storage_revision=actual.command.storage_revision,
                record=invalid_record,
            )
        }
    )
    binder._control.get_history_at = lambda *args, **kwargs: invalid_observation  # type: ignore[method-assign]
    with pytest.raises(FixtureDispatchBindingConflict, match="START command fact"):
        with binder.bind(intent, fixture_test_only=True):
            pytest.fail("invalid START entered")


def test_normalizable_escaped_port_models_do_not_escape_bound_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    real_register = intents.register

    class EscapedIntentStore:
        def get_intent(self, intent_id: str) -> Any:
            return intents.get_intent(intent_id)

        def get_submission_intent(self, submission_id: str) -> Any:
            return intents.get_submission_intent(submission_id)

        def register(self, value: FixtureDispatchIntent) -> Any:
            stored = real_register(value)
            return type(stored).model_construct(
                intent=stored.intent.model_dump(mode="python", warnings=False),
                receipt=stored.receipt.model_dump(mode="python", warnings=False),
            )

    class EscapedControl(SQLiteRuntimeControlStore):
        def get_history_at(self, revision: int, *, owner_generation: int, command_id: str) -> Any:
            stored = super().get_history_at(
                revision, owner_generation=owner_generation, command_id=command_id
            )
            assert stored is not None
            return RuntimeControlHistoryObservation.model_construct(
                runtime_id=stored.runtime_id,
                revision=stored.revision,
                owner_generation=stored.owner_generation,
                command_id=stored.command_id,
                receipt=stored.receipt.model_dump(mode="python", warnings=False),
                owner=None if stored.owner is None else stored.owner.model_dump(mode="python"),
                command=None
                if stored.command is None
                else stored.command.model_dump(mode="python"),
            )

    binder._intents = EscapedIntentStore()  # type: ignore[assignment]
    original_control = binder._control
    binder._control = EscapedControl(
        original_control._path,
        "runtime.prepare",
        mode="FIXTURE_DISPATCH",
        clock=lambda: NOW,
    )
    with binder.bind(intent, fixture_test_only=True) as bound:
        assert bound.original.intent.owner_identity == intent.owner_identity
        assert bound.original.receipt.intent_sha256 == intent.intent_sha256
        assert bound.control_observation.owner is not None
        assert bound.control_observation.owner.record.identity == intent.owner_identity
        bound.validate()


def test_body_exception_releases_preparation_lease_without_hiding_body_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    with pytest.raises(RuntimeError, match="caller failure"):
        with binder.bind(intent, fixture_test_only=True):
            raise RuntimeError("caller failure")
    with binder._preparer.prepare(intent.submission_receipt.submission_id) as prepared:
        prepared.validate()


def test_body_error_stays_primary_when_lease_release_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    prepare = binder._preparer._prepare

    def fail_close_after_real_release(submission_id: str) -> Any:
        prepared = prepare(submission_id)
        close = prepared._lease.close

        def close_then_fail() -> None:
            close()
            raise LocalOwnerUnavailable("private release diagnostic")

        prepared._lease.close = close_then_fail  # type: ignore[method-assign]
        return prepared

    binder._preparer._prepare = fail_close_after_real_release  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="caller failure") as error:
        with binder.bind(intent, fixture_test_only=True):
            raise RuntimeError("caller failure")
    assert isinstance(error.value.__cause__, StorageUnavailable)
    assert "private release diagnostic" not in str(error.value.__cause__)


def test_normal_exit_propagates_lease_release_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    prepare = binder._preparer._prepare

    def fail_close_after_real_release(submission_id: str) -> Any:
        prepared = prepare(submission_id)
        close = prepared._lease.close

        def close_then_fail() -> None:
            close()
            raise LocalOwnerUnavailable("private release diagnostic")

        prepared._lease.close = close_then_fail  # type: ignore[method-assign]
        return prepared

    binder._preparer._prepare = fail_close_after_real_release  # type: ignore[method-assign]
    with pytest.raises(StorageUnavailable, match="Task owner lock release failed"):
        with binder.bind(intent, fixture_test_only=True):
            pass


def test_registration_failure_releases_lease_and_keeps_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)

    class FailingStore:
        def get_intent(self, intent_id: str) -> Any:
            return intents.get_intent(intent_id)

        def get_submission_intent(self, submission_id: str) -> Any:
            return intents.get_submission_intent(submission_id)

        def register(self, value: FixtureDispatchIntent) -> Any:
            raise DispatchIntentConflict("standalone intent store conflict")

    binder._intents = FailingStore()  # type: ignore[assignment]
    with pytest.raises(DispatchIntentConflict, match="standalone intent store conflict"):
        with binder.bind(intent, fixture_test_only=True):
            pytest.fail("registration failure yielded a handle")
    assert intents.get_intent(intent.intent_id) is None
    with binder._preparer.prepare(intent.submission_receipt.submission_id) as prepared:
        prepared.validate()


def test_post_registration_refusal_preserves_intent_for_exact_reentry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    original_control = binder._control

    class RefusingControl(SQLiteRuntimeControlStore):
        reads = 0

        def get_history_at(self, revision: int, *, owner_generation: int, command_id: str) -> Any:
            self.reads += 1
            if self.reads == 2:
                return None
            return super().get_history_at(
                revision, owner_generation=owner_generation, command_id=command_id
            )

    binder._control = RefusingControl(
        original_control._path,
        "runtime.prepare",
        mode="FIXTURE_DISPATCH",
        clock=lambda: NOW,
    )
    with pytest.raises(FixtureDispatchBindingMissing):
        with binder.bind(intent, fixture_test_only=True):
            pytest.fail("post-registration refusal yielded a handle")
    original = intents.get_intent(intent.intent_id)
    assert original is not None
    binder._control = original_control
    with binder.bind(intent, fixture_test_only=True) as bound:
        assert bound.original.receipt == original.receipt


def test_same_task_concurrent_binding_obeys_preparation_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    context = multiprocessing.get_context("fork")
    outcomes = context.Queue()
    with binder.bind(intent, fixture_test_only=True):
        process = context.Process(target=_contend_for_same_task, args=(binder, intent, outcomes))
        process.start()
        process.join(10)
        assert not process.is_alive()
        assert process.exitcode == 0
        assert outcomes.get(timeout=2) == "FixturePreparationBusy"


def test_malformed_port_payload_is_sanitized_without_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    secret = "a" * 64

    class MalformedStore:
        def get_intent(self, intent_id: str) -> Any:
            return StoredFixtureDispatchIntent.model_construct(
                intent={"owner_token": secret}, receipt={"owner_token": secret}
            )

        def get_submission_intent(self, submission_id: str) -> Any:
            return None

        def register(self, value: FixtureDispatchIntent) -> Any:
            pytest.fail("malformed retained intent passed validation")

    binder._intents = MalformedStore()  # type: ignore[assignment]
    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        with pytest.raises(
            FixtureDispatchBindingConflict, match="retained dispatch intent is malformed"
        ) as error:
            with binder.bind(intent, fixture_test_only=True):
                pytest.fail("malformed port response entered")
    assert not recorded
    assert secret not in str(error.value)
    assert caplog.text == ""


@pytest.mark.parametrize(
    ("phase", "exit_code", "retained_before_retry"), [("before", 71, False), ("after", 72, True)]
)
def test_process_exit_around_registration_reenters_same_original(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    exit_code: int,
    retained_before_retry: bool,
) -> None:
    binder, intent, intents = _system(tmp_path / "state", monkeypatch)
    process = multiprocessing.get_context("fork").Process(
        target=_crash_during_registration, args=(binder, intent, phase)
    )
    process.start()
    process.join(10)
    assert not process.is_alive()
    assert process.exitcode == exit_code
    retained = intents.get_intent(intent.intent_id)
    assert (retained is not None) is retained_before_retry
    with binder.bind(intent, fixture_test_only=True) as bound:
        assert bound.original.receipt.sequence == 1
    assert intents.get_intent(intent.intent_id) == intents.get_submission_intent(
        intent.submission_receipt.submission_id
    )


@pytest.mark.parametrize("fixture_flag", [False, 1, "true", None])
def test_invalid_flag_and_intent_are_rejected_before_any_store_calls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_flag: object,
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    binder._intents = type(
        "NoStoreCalls",
        (),
        {
            "get_intent": lambda *args: pytest.fail("intent store called"),
            "get_submission_intent": lambda *args: pytest.fail("intent store called"),
            "register": lambda *args: pytest.fail("intent store called"),
        },
    )()
    binder._control.get_history_at = lambda *args, **kwargs: pytest.fail(  # type: ignore[method-assign]
        "control store called"
    )
    with pytest.raises(FixtureDispatchBindingInvalidInput):
        with binder.bind(intent, fixture_test_only=fixture_flag):
            pytest.fail("invalid gate entered")
    with pytest.raises(FixtureDispatchBindingInvalidInput):
        with binder.bind(
            intent.model_copy(update={"control_revision": True}), fixture_test_only=True
        ):
            pytest.fail("malformed input entered")


def test_invalid_escape_hatch_intent_is_revalidated_on_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch)
    malformed = intent.model_copy(update={"control_revision": True})
    with pytest.raises(FixtureDispatchBindingInvalidInput, match="dispatch intent is invalid"):
        with binder.bind(malformed, fixture_test_only=True):
            pytest.fail("malformed intent entered")


def test_wrong_mode_and_missing_history_refuse_before_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "state", monkeypatch, mode="EMPTY_OWNER_ONLY")
    binder._preparer.prepare = lambda *args: pytest.fail("preparation started")  # type: ignore[method-assign]
    with pytest.raises(FixtureDispatchBindingConflict, match="mode"):
        with binder.bind(intent, fixture_test_only=True):
            pytest.fail("wrong mode entered")
