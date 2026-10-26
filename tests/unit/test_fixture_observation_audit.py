from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import warnings
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import pytest
import test_fixture_dispatch_binding as binding_tests
from fixture_task_specs import LedgerAdapter, make_spec, open_stores, run_spec
from pydantic import ValidationError
from test_fixture_dispatch_binding import _system

from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeOwnerIdentity,
)
from agent_harness.control_plane.fixture_dispatch_binding import FixtureDispatchBindingInvalidInput
from agent_harness.control_plane.fixture_observation_audit import (
    FixtureObservationAudit,
    FixtureObservationAuditConflict,
    FixtureObservationAuditInvalidInput,
    FixtureObservationAuditMissing,
    audit_fixture_dispatch_observation,
)
from agent_harness.core.fixture_task import FixtureTaskObservation
from agent_harness.core.offline_run import OfflineRunDriver
from agent_harness.state.dispatch import StoredFixtureDispatchIntent
from agent_harness.state.dispatch_observations import (
    FixtureDispatchObservation,
    FixtureRunnerObservationClaim,
    StoredFixtureDispatchObservation,
)
from agent_harness.state.execution import ExecutionWriteReceipt, ExecutionWriteRequest
from agent_harness.state.interfaces import StorageCorruptionError, StorageUnavailable
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RegisterCommand,
    RuntimeControlWriteRequest,
)
from agent_harness.state.sqlite_dispatch_observations import SQLiteFixtureDispatchObservationStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore
from agent_harness.state.tasks import TaskClosurePortsMissing, TaskKey, TaskWriteReceipt

NOW = datetime(2026, 10, 26, 8, tzinfo=UTC)
CONTROL_NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)


def _observation(
    bound: Any,
    claim: FixtureRunnerObservationClaim,
    observation_id: str = "observation.audit",
    *,
    observer_identity: RuntimeOwnerIdentity | None = None,
    control_revision: int | None = None,
    start_command_id: str | None = None,
) -> FixtureDispatchObservation:
    intent = bound.original.intent
    return FixtureDispatchObservation(
        test_only=True,
        observation_id=observation_id,
        original=bound.original,
        observer_identity=observer_identity or intent.owner_identity,
        control_revision=control_revision or intent.control_revision,
        start_command_id=start_command_id or intent.start_command_id,
        observed_at=NOW,
        runner_observation=claim,
    )


def _retained(root: Path, runtime_id: str, observation: FixtureDispatchObservation) -> Any:
    store = SQLiteFixtureDispatchObservationStore(
        root / "observations.sqlite", runtime_id, clock=lambda: NOW
    )
    return store, store.register(observation)


def _snapshot_files(*roots: Path) -> dict[tuple[int, str], bytes]:
    return {
        (index, path.relative_to(root).as_posix()): path.read_bytes()
        for index, root in enumerate(roots)
        for path in root.rglob("*")
        if path.is_file()
    }


def _replace_observation(
    ports: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    transform: Callable[[FixtureDispatchObservation], FixtureDispatchObservation],
) -> None:
    store = ports["observations"]
    stored = store.get_observation("observation.audit")
    assert stored is not None
    observation = transform(stored.observation)
    receipt_updates: dict[str, Any] = {"observation_sha256": observation.observation_sha256}
    if observation.original.receipt != stored.receipt.intent_receipt:
        receipt_updates["intent_receipt"] = observation.original.receipt
    receipt = stored.receipt.model_copy(update=receipt_updates)
    replacement = StoredFixtureDispatchObservation(observation=observation, receipt=receipt)
    monkeypatch.setattr(store, "get_observation", lambda _observation_id: replacement)


def _audit_real(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    adapter: LedgerAdapter,
    authorizer: Any = None,
    claim_status: str | None = None,
    evaluation_failure: bool = False,
    cancellation: asyncio.Event | None = None,
    before_audit: Callable[[dict[str, Any], Path], None] | None = None,
    claim_run_at_closure: bool = False,
) -> tuple[FixtureObservationAudit, int, Path, Any, Any]:
    if evaluation_failure:
        current = getattr(binding_tests, "_spec")

        def failed_spec(revision: int = 1) -> Any:
            base = current(revision)
            return make_spec(config=base.snapshot, expected=(b"audit expected bytes differ\n",))

        monkeypatch.setattr(binding_tests, "_spec", failed_spec)
    binder, intent, _intents = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        spec = bound.preparation.spec
        state = bound.preparation.state_directory
        runner_kwargs = {} if authorizer is None else {"authorizer": authorizer}
        if cancellation is not None:
            runner_kwargs["cancellation"] = cancellation
        returned = run_spec(spec, state, adapter, **runner_kwargs)
        ports = open_stores(state)
        run_revision = returned.run_storage_revision
        if returned.status == "CLOSED":
            current_run = ports["execution"].get_run_bundle(spec.scope)
            assert current_run is not None
            advanced = ports["execution"].write_run_bundle(
                ExecutionWriteRequest(
                    write_id="audit.run.advance",
                    bundle=current_run.bundle,
                    expected_revision=current_run.storage_revision,
                )
            )
            run_revision = advanced.stored.storage_revision
            if claim_run_at_closure:
                task = ports["tasks"].get_task(
                    TaskKey(project_id=spec.task.project_id, task_id=spec.task.task_id)
                )
                assert task is not None and task.closure is not None
                run_revision = task.closure.run_storage_revision
        status = (
            returned.status
            if claim_status is None
            else cast(
                Literal[
                    "CLOSED",
                    "WAITING_RECONCILIATION",
                    "CANCELLED_BEFORE_DISPATCH",
                    "BUSY",
                ],
                claim_status,
            )
        )
        observation = _observation(
            bound,
            FixtureRunnerObservationClaim(
                spec_digest=spec.digest,
                status=status,
                task_state=returned.task_state if claim_status in (None, "CLOSED") else None,
                task_storage_revision=returned.task_storage_revision,
                run_storage_revision=run_revision,
            ),
        )
        observation_store, stored = _retained(
            tmp_path, intent.owner_identity.runtime_id, observation
        )
        ports["runs"] = ports["execution"]
        ports["control"] = binder._control
        ports["observations"] = observation_store
        ports["intents"] = binder._intents
        ports["bound"] = bound
        ports["spec"] = spec
        ports["adapter"] = adapter
        ports["runner_observation"] = returned
        if before_audit is not None:
            before_audit(ports, state)
        before = _snapshot_files(tmp_path)
        result = audit_fixture_dispatch_observation(
            bound,
            stored.receipt.observation_id,
            observations=ports["observations"],
            control=binder._control,
            tasks=ports["tasks"],
            runs=ports["runs"],
            invocations=ports["invocations"],
            fixture_test_only=True,
        )
        repeated = audit_fixture_dispatch_observation(
            bound,
            stored.receipt.observation_id,
            observations=ports["observations"],
            control=binder._control,
            tasks=ports["tasks"],
            runs=ports["runs"],
            invocations=ports["invocations"],
            fixture_test_only=True,
        )
        assert repeated == result
        assert _snapshot_files(tmp_path) == before
        return result, adapter.calls, state, observation_store, stored


def test_audit_result_is_frozen_strict_and_has_only_support_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        observation = _observation(
            bound,
            FixtureRunnerObservationClaim(spec_digest=bound.preparation.spec.digest, status="BUSY"),
        )
        store, retained = _retained(tmp_path, intent.owner_identity.runtime_id, observation)
        del store
        result = FixtureObservationAudit(
            observation_receipt=retained.receipt,
            claimed_status="BUSY",
            support="CALLER_REPORT_ONLY",
        )
        assert result == FixtureObservationAudit.model_validate_json(result.model_dump_json())
        assert FixtureObservationAudit.model_json_schema()["additionalProperties"] is False
        assert set(result.model_dump(mode="python")) == {
            "schema_version",
            "observation_receipt",
            "claimed_status",
            "support",
            "task_storage_revision",
            "run_storage_revision",
            "closure_run_storage_revision",
            "task_state",
        }
        with pytest.raises(ValidationError):
            FixtureObservationAudit.model_validate(
                {**result.model_dump(), "retry_authorized": True}
            )
        with pytest.raises(ValidationError):
            setattr(result, "support", "JOURNAL_CLOSURE")
        base = result.model_dump(mode="python")
        invalid_shapes = (
            {**base, "support": "SCOPED_REVISIONS"},
            {
                **base,
                "claimed_status": "CLOSED",
                "support": "JOURNAL_CLOSURE",
                "task_storage_revision": 1,
                "run_storage_revision": 1,
            },
            {
                **base,
                "claimed_status": "WAITING_RECONCILIATION",
                "support": "CALLER_REPORT_ONLY",
                "task_storage_revision": 1,
                "run_storage_revision": 1,
            },
            {
                **base,
                "claimed_status": "CLOSED",
                "support": "JOURNAL_CLOSURE",
                "task_storage_revision": 1,
                "run_storage_revision": 1,
                "closure_run_storage_revision": 2,
                "task_state": "COMPLETED",
            },
            {**base, "schema_version": 2},
        )
        for invalid in invalid_shapes:
            with pytest.raises(ValidationError):
                FixtureObservationAudit.model_validate(invalid)
        for invalid_revision in (True, 1.0, "1", 0, 2**63):
            for field in ("task_storage_revision", "run_storage_revision"):
                with pytest.raises(ValidationError):
                    FixtureObservationAudit.model_validate(
                        {
                            **base,
                            "claimed_status": "WAITING_RECONCILIATION",
                            "support": "SCOPED_REVISIONS",
                            "task_storage_revision": 1,
                            "run_storage_revision": 1,
                            field: invalid_revision,
                        }
                    )
        maximum = FixtureObservationAudit.model_validate(
            {
                **base,
                "claimed_status": "WAITING_RECONCILIATION",
                "support": "SCOPED_REVISIONS",
                "task_storage_revision": 2**63 - 1,
                "run_storage_revision": 2**63 - 1,
            }
        )
        assert maximum.task_storage_revision == maximum.run_storage_revision == 2**63 - 1


def test_closed_report_is_supported_by_journal_verified_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, state, observation_store, stored = _audit_real(
        tmp_path, monkeypatch, adapter=LedgerAdapter()
    )
    assert result.claimed_status == "CLOSED"
    assert result.support == "JOURNAL_CLOSURE"
    assert result.task_state == "COMPLETED"
    assert result.closure_run_storage_revision is not None
    assert result.run_storage_revision is not None
    assert result.closure_run_storage_revision < result.run_storage_revision
    assert calls == 1
    assert observation_store.get_observation(stored.receipt.observation_id) == stored
    scope = result.observation_receipt.intent_receipt.scope
    head = open_stores(state)["tasks"].get_task_revision(
        TaskKey(project_id=scope.project_id, task_id=scope.task_id), 1
    )
    assert head is not None


@pytest.mark.parametrize(
    ("scenario", "authorizer", "task_state", "evaluation_failure"),
    [
        ("SUCCESS", "deny", "FAILED", False),
        ("CANCELLATION", None, "CANCELLED", False),
        ("TRANSIENT_FAILURE", None, "FAILED", False),
        ("SUCCESS", None, "FAILED", True),
    ],
)
def test_failed_and_cancelled_closures_are_audited_without_another_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    authorizer: str | None,
    task_state: str,
    evaluation_failure: bool,
) -> None:
    from fixture_task_specs import deny_action

    adapter = LedgerAdapter(scenario)  # type: ignore[arg-type]
    result, calls, _state, _store, _stored = _audit_real(
        tmp_path,
        monkeypatch,
        adapter=adapter,
        authorizer=deny_action if authorizer else None,
        evaluation_failure=evaluation_failure,
    )
    assert result.claimed_status == "CLOSED"
    assert result.support == "JOURNAL_CLOSURE"
    assert result.task_state == task_state
    assert calls == 1


def test_waiting_status_remains_a_caller_claim_after_terminal_progression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, _state, _store, _stored = _audit_real(
        tmp_path,
        monkeypatch,
        adapter=LedgerAdapter(),
        claim_status="WAITING_RECONCILIATION",
    )
    assert result.claimed_status == "WAITING_RECONCILIATION"
    assert result.support == "SCOPED_REVISIONS"
    assert result.task_state is None
    assert result.closure_run_storage_revision is None
    assert calls == 1


def test_waiting_unknown_outcome_is_supported_only_by_scoped_revisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, calls, _state, _store, _stored = _audit_real(
        tmp_path, monkeypatch, adapter=LedgerAdapter("UNKNOWN_OUTCOME")
    )
    assert result.claimed_status == "WAITING_RECONCILIATION"
    assert result.support == "SCOPED_REVISIONS"
    assert result.task_state is None
    assert calls == 1


def test_dispatched_without_response_stays_waiting_and_has_scoped_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        spec = bound.preparation.spec
        root = tmp_path / "crash"
        state = root / "state"
        state.mkdir(parents=True)
        (root / "spec.json").write_text(spec.model_dump_json(), encoding="ascii")
        (root / "scenario.json").write_text(
            json.dumps({"scenario": "SUCCESS", "deny": False}), encoding="ascii"
        )
        worker = Path(__file__).resolve().parents[1] / "fixture_task_crash_worker.py"
        environment = {
            "PATH": os.defpath,
            "PYTHONNOUSERSITE": "1",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
        }
        crashed = subprocess.run(
            [sys.executable, str(worker), str(root), "dispatch_after"],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
            env=environment,
        )
        assert crashed.returncode == 71
        resumed_process = subprocess.run(
            [sys.executable, str(worker), str(root), "plain"],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
            env=environment,
        )
        assert resumed_process.returncode == 0, resumed_process.stderr
        runner_json = next(
            line for line in resumed_process.stdout.splitlines() if line.startswith("{")
        )
        returned = FixtureTaskObservation.model_validate_json(runner_json)
        assert returned.status == "WAITING_RECONCILIATION"
        ports = open_stores(state)
        invocation = ports["invocations"].get_invocation_for_attempt(
            spec.run.run.scope, spec.run.attempts[0].attempt_id
        )
        assert invocation is not None and invocation.phase == "DISPATCHED"
        observation = _observation(
            bound,
            FixtureRunnerObservationClaim(
                spec_digest=spec.digest,
                status=returned.status,
                task_storage_revision=returned.task_storage_revision,
                run_storage_revision=returned.run_storage_revision,
            ),
            "observation.audit.dispatched",
        )
        store, retained = _retained(tmp_path, intent.owner_identity.runtime_id, observation)
        result = audit_fixture_dispatch_observation(
            bound,
            retained.receipt.observation_id,
            observations=store,
            control=binder._control,
            tasks=ports["tasks"],
            runs=ports["execution"],
            invocations=ports["invocations"],
            fixture_test_only=True,
        )
        assert result.support == "SCOPED_REVISIONS"
        assert result.task_state is None
        assert (
            ports["invocations"]
            .get_invocation_for_attempt(spec.run.run.scope, spec.run.attempts[0].attempt_id)
            .phase
            == "DISPATCHED"
        )


def test_cancellation_before_dispatch_remains_a_caller_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancellation = asyncio.Event()
    cancellation.set()
    result, calls, _state, _store, _stored = _audit_real(
        tmp_path,
        monkeypatch,
        adapter=LedgerAdapter(),
        cancellation=cancellation,
    )
    assert result.claimed_status == "CANCELLED_BEFORE_DISPATCH"
    assert result.support == "SCOPED_REVISIONS"
    assert result.task_state is None
    assert calls == 0


def test_pre_dispatch_cancellation_remains_caller_only_after_later_progression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cancellation = asyncio.Event()
    cancellation.set()
    adapter = LedgerAdapter()

    def progress_after_report(ports: dict[str, Any], state: Path) -> None:
        resumed = run_spec(ports["spec"], state, adapter)
        assert resumed.status == "CLOSED"

    result, calls, _state, _store, _stored = _audit_real(
        tmp_path,
        monkeypatch,
        adapter=adapter,
        cancellation=cancellation,
        before_audit=progress_after_report,
    )
    assert result.claimed_status == "CANCELLED_BEFORE_DISPATCH"
    assert result.support == "SCOPED_REVISIONS"
    assert result.task_state is None
    assert calls == 1


@pytest.mark.parametrize("port", ["tasks", "execution", "invocations"])
def test_missing_exact_execution_receipts_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, port: str
) -> None:
    def remove_exact(_ports: dict[str, Any], _state: Path) -> None:
        if port == "tasks":
            monkeypatch.setattr(
                _ports["tasks"],
                "get_task_revision",
                lambda *_args, **_kwargs: None,
            )
        elif port == "execution":

            class MissingRuns:
                def get_run_revision(self, *_args: Any, **_kwargs: Any) -> None:
                    return None

            _ports["runs"] = MissingRuns()
        else:

            class MissingInvocations:
                def get_invocation_for_attempt(self, *_args: Any, **_kwargs: Any) -> None:
                    return None

            _ports["invocations"] = MissingInvocations()

    with pytest.raises(FixtureObservationAuditMissing):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=remove_exact,
        )


def test_missing_retained_observation_is_distinct_from_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def remove_observation(ports: dict[str, Any], _state: Path) -> None:
        monkeypatch.setattr(ports["observations"], "get_observation", lambda _observation_id: None)

    with pytest.raises(FixtureObservationAuditMissing):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=remove_observation,
        )


def test_task_store_missing_closure_ports_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def remove_closure_ports(ports: dict[str, Any], state: Path) -> None:
        driver = OfflineRunDriver(state, fixture_test_only=True)
        ports["tasks"] = SQLiteTaskStore(
            state / "tasks.sqlite", driver.configuration_store, driver.execution_store
        )

    with pytest.raises(TaskClosurePortsMissing):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=remove_closure_ports,
        )


@pytest.mark.parametrize("identity", ["original", "observer"])
def test_mismatching_retained_original_or_observer_identity_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, identity: str
) -> None:
    def change_identity(ports: dict[str, Any], _state: Path) -> None:
        def transform(observation: FixtureDispatchObservation) -> FixtureDispatchObservation:
            if identity == "original":
                intent = observation.original.intent.model_copy(
                    update={"requested_at": CONTROL_NOW + timedelta(seconds=1)}
                )
                intent_receipt = observation.original.receipt.model_copy(
                    update={"intent_sha256": intent.intent_sha256}
                )
                original = StoredFixtureDispatchIntent(intent=intent, receipt=intent_receipt)
                return observation.model_copy(update={"original": original})
            observer = observation.observer_identity.model_copy(update={"owner_token": "d" * 64})
            return observation.model_copy(update={"observer_identity": observer})

        _replace_observation(ports, monkeypatch, transform)

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_identity,
        )


def test_prepared_spec_digest_is_revalidated_against_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_spec(ports: dict[str, Any], _state: Path) -> None:
        prepared = ports["bound"].preparation
        prepared._spec = prepared.spec.model_copy(
            update={"report_artifact_id": "artifact.report.changed"}
        )

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_spec,
        )


@pytest.mark.parametrize("port", ["task", "run"])
def test_wrong_exact_receipt_revision_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, port: str
) -> None:
    def change_revision(ports: dict[str, Any], _state: Path) -> None:
        if port == "task":
            original = ports["tasks"].get_task_revision

            def wrong_task_revision(key: Any, revision: int) -> Any:
                receipt = original(key, revision)
                if receipt is None:
                    return None
                return receipt.model_copy(
                    update={
                        "stored": receipt.stored.model_copy(
                            update={"storage_revision": revision + 1}
                        )
                    }
                )

            monkeypatch.setattr(ports["tasks"], "get_task_revision", wrong_task_revision)
        else:
            original_runs = ports["runs"]

            class WrongRunRevision:
                def get_run_revision(self, scope: Any, revision: int) -> Any:
                    receipt = original_runs.get_run_revision(scope, revision)
                    if receipt is None:
                        return None
                    return receipt.model_copy(
                        update={
                            "stored": receipt.stored.model_copy(
                                update={"storage_revision": revision + 1}
                            )
                        }
                    )

            ports["runs"] = WrongRunRevision()

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_revision,
        )


@pytest.mark.parametrize("port", ["task", "run"])
def test_wrong_exact_receipt_scope_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, port: str
) -> None:
    def change_scope(ports: dict[str, Any], _state: Path) -> None:
        if port == "task":
            original = ports["tasks"].get_task_revision

            def wrong_task_scope(key: Any, revision: int) -> Any:
                receipt = original(key, revision)
                assert receipt is not None
                data = receipt.model_dump(mode="python", warnings=False)
                data["stored"]["task"]["task_id"] = "task.other"
                return TaskWriteReceipt.model_validate(data)

            monkeypatch.setattr(ports["tasks"], "get_task_revision", wrong_task_scope)
        else:
            original_runs = ports["runs"]

            class WrongRunScope:
                def get_run_revision(self, scope: Any, revision: int) -> Any:
                    receipt = original_runs.get_run_revision(scope, revision)
                    assert receipt is not None
                    data = receipt.model_dump(mode="python", warnings=False)
                    bundle = data["stored"]["bundle"]
                    scopes = [
                        bundle["run"]["scope"],
                        *(step["scope"] for step in bundle["steps"]),
                        *(attempt["scope"] for attempt in bundle["attempts"]),
                        *(artifact["scope"] for artifact in bundle["artifacts"]),
                        *(
                            reference["scope"]
                            for reference in (
                                *bundle["task"]["result_artifact_refs"],
                                *bundle["task"]["validation_artifact_refs"],
                            )
                        ),
                        *(action["intent"]["scope"] for action in bundle["actions"]),
                        *(approval["binding"]["scope"] for approval in bundle["approvals"]),
                    ]
                    for item in scopes:
                        item["run_id"] = "run.other"
                    return ExecutionWriteReceipt.model_validate(data)

            ports["runs"] = WrongRunScope()

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_scope,
        )


def test_full_invocation_plan_mismatch_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_plan(ports: dict[str, Any], _state: Path) -> None:
        original = ports["invocations"].get_invocation_for_attempt

        def mismatched(scope: Any, attempt_id: str) -> Any:
            record = original(scope, attempt_id)
            assert record is not None
            request = record.plan.request.model_copy(update={"request_id": "request.drift"})
            plan = record.plan.model_copy(update={"request": request})
            return record.model_copy(
                update={"plan": plan, "phase": "PLANNED", "dispatched_at": None, "receipt": None}
            )

        monkeypatch.setattr(ports["invocations"], "get_invocation_for_attempt", mismatched)

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter("UNKNOWN_OUTCOME"),
            before_audit=change_plan,
        )


def test_closed_claimed_task_state_mismatch_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def change_claim(ports: dict[str, Any], _state: Path) -> None:
        def transform(observation: FixtureDispatchObservation) -> FixtureDispatchObservation:
            claim = observation.runner_observation.model_copy(update={"task_state": "FAILED"})
            return observation.model_copy(update={"runner_observation": claim})

        _replace_observation(ports, monkeypatch, transform)

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_claim,
        )


def test_closure_fingerprint_mismatch_on_audit_invocation_port_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def alter_external_receipt(ports: dict[str, Any], _state: Path) -> None:
        original = ports["invocations"]

        class DifferentReceipt:
            def get_invocation_for_attempt(self, scope: Any, attempt_id: str) -> Any:
                record = original.get_invocation_for_attempt(scope, attempt_id)
                assert record is not None and record.receipt is not None
                response = record.receipt.response
                result = response.exchange.result
                assert result is not None
                exchange = response.exchange.model_copy(
                    update={
                        "result": result.model_copy(
                            update={"observed_at": result.observed_at + timedelta(microseconds=1)}
                        )
                    }
                )
                receipt = record.receipt.model_copy(
                    update={"response": response.model_copy(update={"exchange": exchange})}
                )
                return record.model_copy(update={"receipt": receipt})

        ports["invocations"] = DifferentReceipt()

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=alter_external_receipt,
        )


@pytest.mark.parametrize("missing", [False, True])
def test_corrupt_or_missing_closure_report_evidence_propagates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    def damage_report(ports: dict[str, Any], _state: Path) -> None:
        content = ports["tasks"]._content_store
        assert content is not None
        monkeypatch.setattr(
            content,
            "read_artifact",
            (lambda _record: None) if missing else (lambda _record: b"corrupt report bytes"),
        )

    expected = StorageUnavailable if missing else StorageCorruptionError
    with pytest.raises(expected):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=damage_report,
        )


def test_identical_exact_run_revision_is_cached_per_audit_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: dict[int, int] = {}

    def count_reads(ports: dict[str, Any], _state: Path) -> None:
        original = ports["runs"]

        class CountingRuns:
            def get_run_revision(self, scope: Any, revision: int) -> Any:
                reads[revision] = reads.get(revision, 0) + 1
                return original.get_run_revision(scope, revision)

        ports["runs"] = CountingRuns()

    _audit_real(
        tmp_path,
        monkeypatch,
        adapter=LedgerAdapter(),
        before_audit=count_reads,
        claim_run_at_closure=True,
    )
    assert reads == {1: 2, 5: 2}


def test_audit_uses_no_clock_or_write_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbid_effects(ports: dict[str, Any], _state: Path) -> None:
        def forbidden(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("audit invoked a clock or write port")

        for port, names in (
            (ports["control"], ("_clock", "apply")),
            (ports["observations"], ("_clock", "register")),
            (ports["intents"], ("register",)),
            (ports["tasks"], ("write_task",)),
            (ports["execution"], ("write_run_bundle",)),
            (
                ports["invocations"],
                ("register_invocation", "mark_dispatched", "record_response"),
            ),
            (ports["content"], ("put", "delete")),
        ):
            for name in names:
                if hasattr(port, name):
                    monkeypatch.setattr(port, name, forbidden)

    result, calls, _state, _store, _stored = _audit_real(
        tmp_path,
        monkeypatch,
        adapter=LedgerAdapter(),
        before_audit=forbid_effects,
    )
    assert result.support == "JOURNAL_CLOSURE"
    assert calls == 1


def test_malformed_serialization_warning_is_sanitized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Poison:
        def __repr__(self) -> str:
            return "private owner token secret"

    def corrupt_run(ports: dict[str, Any], _state: Path) -> None:
        task = ports["tasks"].get_task(
            TaskKey(project_id="project.publish", task_id="task.publish")
        )
        assert task is not None and task.current_run is not None
        scope = task.current_run
        target = ports["execution"].get_run_bundle(scope)
        assert target is not None

        class CorruptRuns:
            def get_run_revision(self, _scope: Any, revision: int) -> Any:
                if revision == target.storage_revision:
                    return ExecutionWriteReceipt.model_construct(
                        write_id="write.secret",
                        stored=Poison(),
                        committed_at=NOW,
                    )
                return ports["execution"].get_run_revision(scope, revision)

        ports["runs"] = CorruptRuns()

    with warnings.catch_warnings(record=True) as emitted:
        warnings.simplefilter("always")
        with pytest.raises(FixtureObservationAuditConflict) as raised:
            _audit_real(
                tmp_path,
                monkeypatch,
                adapter=LedgerAdapter(),
                before_audit=corrupt_run,
            )
    assert "secret" not in str(raised.value)
    assert emitted == []


@pytest.mark.parametrize("selected", ["claimed", "closure"])
@pytest.mark.parametrize("pin", ["task_inputs", "run", "step", "attempt"])
def test_selected_run_bundle_pin_drift_refuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    selected: str,
    pin: str,
) -> None:
    def drift_selected_bundle(ports: dict[str, Any], _state: Path) -> None:
        task = ports["tasks"].get_task(
            TaskKey(project_id="project.publish", task_id="task.publish")
        )
        assert task is not None and task.closure is not None and task.current_run is not None
        run_head = ports["execution"].get_run_bundle(task.current_run)
        assert run_head is not None
        target = (
            run_head.storage_revision
            if selected == "claimed"
            else task.closure.run_storage_revision
        )
        original_runs = ports["runs"]

        class DriftingRuns:
            def get_run_revision(self, scope: Any, revision: int) -> Any:
                receipt = original_runs.get_run_revision(scope, revision)
                if receipt is None or revision != target:
                    return receipt
                data = receipt.model_dump(mode="python", warnings=False)
                bundle = data["stored"]["bundle"]
                if pin == "task_inputs":
                    bundle["task"]["goal"] += " drift"
                elif pin == "run":
                    bundle["run"]["created_at"] -= timedelta(microseconds=1)
                elif pin == "step":
                    bundle["steps"][0]["description"] += " drift"
                else:
                    bundle["attempts"][0]["attempt_number"] += 1
                return ExecutionWriteReceipt.model_validate(data)

        ports["runs"] = DriftingRuns()

    with pytest.raises(FixtureObservationAuditConflict):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=drift_selected_bundle,
        )


@pytest.mark.parametrize("failure", ["missing", "state"])
def test_closure_pinned_run_missing_or_wrong_state_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    def change_closure_run(ports: dict[str, Any], _state: Path) -> None:
        task = ports["tasks"].get_task(
            TaskKey(project_id="project.publish", task_id="task.publish")
        )
        assert task is not None and task.closure is not None
        target = task.closure.run_storage_revision
        original = ports["runs"]

        class ChangedClosureRun:
            def get_run_revision(self, scope: Any, revision: int) -> Any:
                receipt = original.get_run_revision(scope, revision)
                if revision != target:
                    return receipt
                if failure == "missing":
                    return None
                assert receipt is not None
                data = receipt.model_dump(mode="python", warnings=False)
                data["stored"]["bundle"]["run"]["state"] = "FAILED"
                return ExecutionWriteReceipt.model_validate(data)

        ports["runs"] = ChangedClosureRun()

    error = (
        FixtureObservationAuditMissing if failure == "missing" else FixtureObservationAuditConflict
    )
    with pytest.raises(error):
        _audit_real(
            tmp_path,
            monkeypatch,
            adapter=LedgerAdapter(),
            before_audit=change_closure_run,
        )


def test_busy_is_caller_only_and_does_not_read_execution_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        observation = _observation(
            bound,
            FixtureRunnerObservationClaim(spec_digest=bound.preparation.spec.digest, status="BUSY"),
        )
        store, retained = _retained(tmp_path, intent.owner_identity.runtime_id, observation)

        class ForbiddenTaskStore(SQLiteTaskStore):
            def get_task_revision(self, *_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("BUSY read a Task")

        class ForbiddenRunStore:
            def get_run_revision(self, *_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("BUSY read a Run")

        class ForbiddenInvocationStore:
            def get_invocation_for_attempt(self, *_args: Any, **_kwargs: Any) -> Any:
                raise AssertionError("BUSY read an invocation")

        result = audit_fixture_dispatch_observation(
            bound,
            retained.receipt.observation_id,
            observations=store,
            control=binder._control,
            tasks=object.__new__(ForbiddenTaskStore),
            runs=ForbiddenRunStore(),
            invocations=ForbiddenInvocationStore(),
            fixture_test_only=True,
        )
        assert result.support == "CALLER_REPORT_ONLY"
        assert result.task_storage_revision is None
        assert result.run_storage_revision is None
        absent_ports_result = audit_fixture_dispatch_observation(
            bound,
            retained.receipt.observation_id,
            observations=store,
            control=binder._control,
            fixture_test_only=True,
        )
        assert absent_ports_result == result


def test_historical_terminal_observer_and_distinct_later_generation_are_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    control = binder._control
    with binder.bind(intent, fixture_test_only=True) as bound:
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.stop.register",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=3,
                operation=RegisterCommand(
                    command=RuntimeCommand(
                        command_id="command.audit.stop",
                        runtime_id=intent.owner_identity.runtime_id,
                        actor_ref="actor.audit",
                        operation="STOP",
                        target_generation=1,
                        requested_at=CONTROL_NOW,
                        deadline=CONTROL_NOW + timedelta(minutes=1),
                    )
                ),
            )
        )
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.stop.begin",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=4,
                operation=BeginStop(
                    command_id="command.audit.stop", owner_identity=intent.owner_identity
                ),
            )
        )
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.stop.confirm",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=5,
                operation=ConfirmStop(
                    command_id="command.audit.stop", owner_identity=intent.owner_identity
                ),
            )
        )
        observer_two = RuntimeOwnerIdentity(
            runtime_id=intent.owner_identity.runtime_id,
            generation=2,
            owner_token="f" * 64,
        )
        start_two = RuntimeCommand(
            command_id="command.audit.start.two",
            runtime_id=intent.owner_identity.runtime_id,
            actor_ref="actor.audit",
            operation="START",
            target_generation=1,
            requested_at=CONTROL_NOW,
            deadline=CONTROL_NOW + timedelta(minutes=1),
        )
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.start.register",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=6,
                operation=RegisterCommand(command=start_two),
            )
        )
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.start.claim",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=7,
                operation=ClaimStart(
                    command_id=start_two.command_id,
                    owner_identity=observer_two,
                    process_identity=LocalProcessIdentity(
                        boot_id="01234567-89ab-cdef-0123-456789abcdef",
                        pid=42,
                        start_time_ticks=9,
                    ),
                ),
            )
        )
        control.apply(
            RuntimeControlWriteRequest(
                write_id="audit.start.ready",
                runtime_id=intent.owner_identity.runtime_id,
                expected_revision=8,
                operation=Ready(command_id=start_two.command_id, owner_identity=observer_two),
            )
        )
        store = SQLiteFixtureDispatchObservationStore(
            tmp_path / "observations.sqlite", intent.owner_identity.runtime_id, clock=lambda: NOW
        )
        busy_claim = FixtureRunnerObservationClaim(
            spec_digest=bound.preparation.spec.digest, status="BUSY"
        )
        stopping_report = _observation(
            bound,
            busy_claim,
            "observation.audit.stopping",
            control_revision=5,
        )
        stopping = store.register(stopping_report)
        stopping_result = audit_fixture_dispatch_observation(
            bound,
            stopping.receipt.observation_id,
            observations=store,
            control=control,
            fixture_test_only=True,
        )
        stopped_report = _observation(
            bound,
            busy_claim,
            "observation.audit.stopped",
            control_revision=6,
        )
        stopped = store.register(stopped_report)
        stopped_result = audit_fixture_dispatch_observation(
            bound,
            stopped.receipt.observation_id,
            observations=store,
            control=control,
            fixture_test_only=True,
        )
        later_report = _observation(
            bound,
            busy_claim,
            "observation.audit.generation.two",
            observer_identity=observer_two,
            control_revision=9,
            start_command_id=start_two.command_id,
        )
        later = store.register(later_report)
        later_result = audit_fixture_dispatch_observation(
            bound,
            later.receipt.observation_id,
            observations=store,
            control=control,
            fixture_test_only=True,
        )
        assert stopped_result.observation_receipt == stopped.receipt
        assert later_result.observation_receipt == later.receipt
        assert stopping_result.observation_receipt == stopping.receipt
        assert (
            stopping_result.support
            == stopped_result.support
            == later_result.support
            == "CALLER_REPORT_ONLY"
        )


def test_audit_gates_closed_handle_before_port_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    context = binder.bind(intent, fixture_test_only=True)
    bound = context.__enter__()
    context.__exit__(None, None, None)

    class ForbiddenObservations:
        def get_observation(self, _observation_id: str) -> Any:
            raise AssertionError("closed bound gate was bypassed")

    with pytest.raises(FixtureDispatchBindingInvalidInput):
        audit_fixture_dispatch_observation(
            bound,
            "observation.audit",
            observations=ForbiddenObservations(),  # type: ignore[arg-type]
            control=binder._control,
            fixture_test_only=True,
        )


def test_fixture_gate_precedes_bound_and_port_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:

        class ForbiddenObservations:
            def get_observation(self, _observation_id: str) -> Any:
                raise AssertionError("fixture gate was bypassed")

        with pytest.raises(FixtureObservationAuditInvalidInput):
            audit_fixture_dispatch_observation(
                bound,
                "observation.audit",
                observations=ForbiddenObservations(),  # type: ignore[arg-type]
                control=object(),  # type: ignore[arg-type]
                fixture_test_only=1,  # type: ignore[arg-type]
            )


def test_wrong_mode_is_a_conflict_after_all_input_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        wrong = SQLiteRuntimeControlStore(
            tmp_path / "wrong.sqlite", intent.owner_identity.runtime_id, mode="EMPTY_OWNER_ONLY"
        )

        class NoReadObservations:
            def get_observation(self, _observation_id: str) -> Any:
                raise AssertionError("wrong mode read observations")

        with pytest.raises(FixtureObservationAuditConflict):
            audit_fixture_dispatch_observation(
                bound,
                "observation.audit",
                observations=NoReadObservations(),  # type: ignore[arg-type]
                control=wrong,
                fixture_test_only=True,
            )


def test_missing_execution_ports_are_rejected_only_after_non_busy_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binder, intent, _ = _system(tmp_path / "runtime", monkeypatch)
    with binder.bind(intent, fixture_test_only=True) as bound:
        observation = _observation(
            bound,
            FixtureRunnerObservationClaim(
                spec_digest=bound.preparation.spec.digest,
                status="WAITING_RECONCILIATION",
                task_storage_revision=1,
                run_storage_revision=1,
            ),
        )
        store, retained = _retained(tmp_path, intent.owner_identity.runtime_id, observation)
        with pytest.raises(FixtureObservationAuditInvalidInput):
            audit_fixture_dispatch_observation(
                bound,
                retained.receipt.observation_id,
                observations=store,
                control=binder._control,
                fixture_test_only=True,
            )
