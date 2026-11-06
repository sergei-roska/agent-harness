"""M1-04j acceptance: Task journal closure evidence verified on write and on every read.

Valid closure facts come from the real offline bridge, the M1-04h publisher and the M1-04i
projector. Invalid variants are hand-built from those facts. The ports of the Task store are
trusted capabilities; the tests exercise them through real SQLite stores, direct database edits
and thin delegating views that return altered immutable facts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from test_run_terminal_projection import (
    BASE,
    REPORT_AT,
    RESULT_BYTES,
    Env,
    allow_action,
    deny_action,
    fixed_clock,
    head_bundle,
    head_task,
    make_config,
    make_env,
    make_journal_task,
    make_record,
    make_report,
    project,
    rewrite_run,
    stored_invocation,
    transition_task,
)

import agent_harness.contracts.evaluation as contract_evaluation
import agent_harness.core as core
import agent_harness.core.evaluation as core_evaluation
import agent_harness.core.publication as core_publication
from agent_harness.contracts import (
    ArtifactRecord,
    ArtifactReference,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.core import (
    encode_evaluation_report,
    evaluate_fixture_task,
    publish_evaluation_report,
    publish_result_artifact,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.state import (
    ExecutionWriteReceipt,
    SQLiteTaskStore,
    StorageCorruptionError,
    StorageUnavailable,
    StoredExecutionBundle,
    StoredTaskRecord,
    TaskClosureEvaluation,
    TaskClosureEvidence,
    TaskClosurePortsMissing,
    TaskKey,
    TaskReferenceError,
    TaskStoreConflict,
    TaskWriteReceipt,
    TaskWriteRequest,
    artifact_locator,
    migrate_task_store_v1_to_v2,
)
from agent_harness.state.invocations import ProviderInvocationRecord
from agent_harness.state.tasks import RUN_STATE_ATTEMPT_OUTCOME, validate_task_shape

# ---------------------------------------------------------------------------
# A1: behavior-neutral contracts move
# ---------------------------------------------------------------------------


def test_evaluation_contract_exports_keep_their_identity() -> None:
    for name in (
        "ArtifactCriterionResult",
        "ArtifactExpectation",
        "EvaluationValidationError",
        "FixtureEvaluationPlan",
        "TaskEvaluationReport",
        "task_evaluation_input_sha256",
    ):
        moved = getattr(contract_evaluation, name)
        assert getattr(core, name) is moved
        assert getattr(core_evaluation, name) is moved
    for name in ("decode_evaluation_report", "encode_evaluation_report"):
        moved = getattr(contract_evaluation, name)
        assert getattr(core, name) is moved
        assert getattr(core_publication, name) is moved
    assert core.evaluate_fixture_task is core_evaluation.evaluate_fixture_task


# ---------------------------------------------------------------------------
# Closure-free serialization is byte-identical to the pre-closure format
# ---------------------------------------------------------------------------

_PIN_TASK = (
    '"task":{"schema_version":1,"task_id":"task.pin","project_id":"project.pin",'
    '"snapshot_id":"snapshot.pin","goal":"Pin the journal bytes.",'
    '"constraints":["No external effects."],"acceptance_criteria":["Keep the format."],'
    '"state":"RUNNING","created_at":"2026-03-01T12:00:00Z","updated_at":"2026-03-01T12:00:00Z",'
    '"finished_at":null,"result_artifact_refs":[{"schema_version":1,"artifact_id":"artifact.pin",'
    '"scope":{"schema_version":1,"project_id":"project.pin","task_id":"task.pin",'
    '"run_id":"run.pin"}}],"validation_artifact_refs":[]}'
)
_PIN_RUN = (
    '"current_run":{"schema_version":1,"project_id":"project.pin","task_id":"task.pin",'
    '"run_id":"run.pin"}'
)
_PIN_DIGEST = '"evaluation_plan_sha256":"' + "a" * 64 + '"'
PINNED_REQUEST_JSON = (
    '{"schema_version":1,"write_id":"write.pin",'
    + _PIN_TASK
    + ","
    + _PIN_RUN
    + ","
    + _PIN_DIGEST
    + ',"reason":"Pin the bytes.","expected_revision":3}'
)
PINNED_RECEIPT_JSON = (
    '{"schema_version":1,"write_id":"write.pin","stored":{"schema_version":1,'
    '"storage_revision":4,'
    + _PIN_TASK
    + ","
    + _PIN_RUN
    + ","
    + _PIN_DIGEST
    + '},"reason":"Pin the bytes.","committed_at":"2026-03-01T12:00:00Z"}'
)


def _pin_task() -> tuple[TaskRecord, RunScope]:
    scope = RunScope(project_id="project.pin", task_id="task.pin", run_id="run.pin")
    task = TaskRecord(
        project_id="project.pin",
        task_id="task.pin",
        snapshot_id="snapshot.pin",
        goal="Pin the journal bytes.",
        constraints=("No external effects.",),
        acceptance_criteria=("Keep the format.",),
        state="RUNNING",
        created_at=BASE,
        updated_at=BASE,
        result_artifact_refs=(ArtifactReference(artifact_id="artifact.pin", scope=scope),),
    )
    return task, scope


def test_closure_free_records_serialize_exactly_as_before() -> None:
    task, scope = _pin_task()
    request = TaskWriteRequest(
        write_id="write.pin",
        task=task,
        current_run=scope,
        evaluation_plan_sha256="a" * 64,
        reason="Pin the bytes.",
        expected_revision=3,
    )
    stored = StoredTaskRecord(
        storage_revision=4, task=task, current_run=scope, evaluation_plan_sha256="a" * 64
    )
    receipt = TaskWriteReceipt(
        write_id="write.pin", stored=stored, reason="Pin the bytes.", committed_at=BASE
    )
    assert request.model_dump_json() == PINNED_REQUEST_JSON
    assert receipt.model_dump_json() == PINNED_RECEIPT_JSON
    assert "closure" not in request.model_dump(mode="python")
    assert "closure" not in request.model_dump(mode="json")
    assert "closure" not in stored.model_dump(mode="python")
    # Pre-closure stored bytes still parse and round-trip to the same bytes.
    assert TaskWriteRequest.model_validate_json(PINNED_REQUEST_JSON) == request
    assert TaskWriteReceipt.model_validate_json(PINNED_RECEIPT_JSON).model_dump_json() == (
        PINNED_RECEIPT_JSON
    )


def test_closure_evidence_serializes_only_when_present() -> None:
    task, scope = _pin_task()
    closure = TaskClosureEvidence(
        run_storage_revision=2,
        run_state="FAILED",
        attempt_id="attempt.pin",
        invocation_fingerprint="b" * 64,
    )
    request = TaskWriteRequest(
        write_id="write.pin",
        task=task,
        current_run=scope,
        closure=closure,
        reason="Pin the bytes.",
    )
    dumped = json.loads(request.model_dump_json())
    assert dumped["closure"] == {
        "schema_version": 1,
        "run_storage_revision": 2,
        "run_state": "FAILED",
        "attempt_id": "attempt.pin",
        "invocation_fingerprint": "b" * 64,
        "evaluation": None,
    }
    assert TaskWriteRequest.model_validate_json(request.model_dump_json()) == request


# ---------------------------------------------------------------------------
# Real closure chains
# ---------------------------------------------------------------------------

OTHER_BYTES = b"other bytes for the fixture task\n"
KEY = TaskKey(project_id="project.publish", task_id="task.publish")
DEFAULT_STATE = {
    "passed": "COMPLETED",
    "badbytes": "FAILED",
    "failed": "FAILED",
    "cancelled": "CANCELLED",
}
SCENARIO = {
    "passed": "SUCCESS",
    "badbytes": "SUCCESS",
    "failed": "SUCCESS",
    "cancelled": "CANCELLATION",
}


@dataclass
class Chain:
    env: Env
    kind: str
    tasks: SQLiteTaskStore
    report: Any = None
    path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.path = self.env.paths["tasks"]


def open_tasks(env: Env, **overrides: Any) -> SQLiteTaskStore:
    """Reopen the Task database with the closure ports unless a port is overridden."""
    assert env.driver is not None
    ports: dict[str, Any] = {
        "execution_store": env.execution_store,
        "invocation_history": env.invocation_store,
        "content_store": env.content_store,
    }
    ports.update(overrides)
    return SQLiteTaskStore(
        env.paths["tasks"],
        env.driver.configuration_store,
        ports.pop("execution_store"),
        **ports,
    )


def build_chain(tmp_path: Path, kind: str) -> Chain:
    """Bridge run, publication, evaluation, report publication and terminal Run projection."""
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True, scenario=SCENARIO[kind])  # type: ignore[arg-type]
    authorizer = deny_action if kind == "failed" else allow_action
    observation = asyncio.run(env.driver.run(env.plan, adapter, authorizer=authorizer))
    assert observation.status == "RECEIVED"
    report = None
    if kind in {"passed", "badbytes"}:
        content = RESULT_BYTES if kind == "passed" else OTHER_BYTES
        publish_result_artifact(
            make_record(env.scope, content=content), content, clock=fixed_clock, **env.stores()
        )
        evaluation = make_report(env)
        assert evaluation.passed is (kind == "passed")
        report = publish_evaluation_report(
            evaluation,
            artifact_id="artifact.report",
            created_at=REPORT_AT,
            fixture_test_only=True,
            clock=fixed_clock,
            **env.stores(),
        )
    assert project(env).status == "PROJECTED"
    return Chain(env=env, kind=kind, tasks=open_tasks(env), report=report)


def make_evidence(chain: Chain, **changes: Any) -> TaskClosureEvidence:
    env = chain.env
    run = head_bundle(env)
    receipt = stored_invocation(env).receipt
    assert receipt is not None
    evaluation = None
    if chain.report is not None:
        evaluation = TaskClosureEvaluation(
            report_ref=chain.report.reference,
            report_sha256=chain.report.record.content_sha256,
            plan_sha256=env.evaluation_plan.plan_sha256,
            outcome="PASSED" if chain.kind == "passed" else "FAILED",
        )
    values: dict[str, Any] = {
        "run_storage_revision": run.storage_revision,
        "run_state": run.bundle.run.state,
        "attempt_id": "attempt.publish",
        "invocation_fingerprint": receipt.fingerprint,
        "evaluation": evaluation,
    }
    values.update(changes)
    return TaskClosureEvidence.model_validate(values)


def closing_request(
    chain: Chain,
    state: str | None = None,
    closure: TaskClosureEvidence | None = None,
    *,
    write_id: str = "task.close",
    stamp: Any = None,
    **task_changes: Any,
) -> TaskWriteRequest:
    head = chain.tasks.get_task(KEY)
    assert head is not None
    run = head_bundle(chain.env)
    finished = max(head.task.updated_at, run.bundle.run.updated_at) if stamp is None else stamp
    data = head.task.model_dump(mode="python")
    data.update(state=state or DEFAULT_STATE[chain.kind], updated_at=finished, finished_at=finished)
    data.update(task_changes)
    return TaskWriteRequest(
        write_id=write_id,
        task=TaskRecord.model_validate(data),
        current_run=head.current_run,
        evaluation_plan_sha256=head.evaluation_plan_sha256,
        closure=make_evidence(chain) if closure is None else closure,
        reason="Close the fixture Task.",
        expected_revision=head.storage_revision,
    )


def close(chain: Chain, **overrides: Any) -> TaskWriteReceipt:
    return chain.tasks.write_task(closing_request(chain, **overrides))


def snapshot_task_journal(chain: Chain) -> tuple[StoredTaskRecord, int]:
    head = chain.tasks.get_task(KEY)
    assert head is not None
    assert chain.tasks.get_task_revision(KEY, head.storage_revision + 1) is None
    return head, head.storage_revision


def edit_database(path: Path, sql: str, parameters: tuple[Any, ...] = ()) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(sql, parameters)
        connection.commit()
    finally:
        connection.close()


def downgrade_task_store_to_v1(path: Path) -> None:
    with sqlite3.connect(path, isolation_level=None) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "CREATE TEMP TABLE task_heads_v1_copy AS SELECT project_id, task_id, "
            "storage_revision, write_id FROM task_heads"
        )
        connection.execute("DROP INDEX task_heads_project_created_task")
        connection.execute("DROP TABLE task_heads")
        connection.execute(
            "CREATE TABLE task_heads (project_id TEXT NOT NULL, task_id TEXT NOT NULL, "
            "storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), "
            "write_id TEXT NOT NULL, PRIMARY KEY(project_id, task_id), "
            "FOREIGN KEY(project_id, task_id, storage_revision, write_id) REFERENCES "
            "write_receipts(project_id, task_id, storage_revision, write_id))"
        )
        connection.execute(
            "INSERT INTO task_heads(project_id, task_id, storage_revision, write_id) "
            "SELECT project_id, task_id, storage_revision, write_id FROM task_heads_v1_copy"
        )
        connection.execute("DROP TABLE temp.task_heads_v1_copy")
        connection.execute("UPDATE metadata SET value='1' WHERE key='format_version'")
        connection.execute("PRAGMA user_version=1")
        connection.commit()


def replace_closing_revision(
    chain: Chain, receipt: TaskWriteReceipt, forged: TaskWriteRequest
) -> None:
    """Directly edit the stored closing revision so it carries the forged request facts."""
    assert forged.write_id == receipt.write_id
    forged_receipt = TaskWriteReceipt(
        write_id=receipt.write_id,
        stored=StoredTaskRecord(
            storage_revision=receipt.stored.storage_revision,
            task=forged.task,
            current_run=forged.current_run,
            evaluation_plan_sha256=forged.evaluation_plan_sha256,
            closure=forged.closure,
        ),
        reason=forged.reason,
        committed_at=receipt.committed_at,
    )
    edit_database(
        chain.path,
        "UPDATE write_receipts SET request_json=?, receipt_json=? WHERE write_id=?",
        (forged.model_dump_json(), forged_receipt.model_dump_json(), receipt.write_id),
    )


def add_artifact(chain: Chain, artifact_id: str, content: bytes, category: str) -> ArtifactRecord:
    """Declare one more Run artifact by raw store writes; the publisher refuses terminal Runs."""
    env = chain.env
    record = make_record(
        env.scope,
        artifact_id=artifact_id,
        content=content,
        created_at=REPORT_AT,
        media_type="application/json",
    )
    env.content_store.save_artifact(record, content)
    rewrite_run(
        env,
        lambda data: data.update(artifacts=[*data["artifacts"], record.model_dump(mode="python")]),
    )
    head = chain.tasks.get_task(KEY)
    assert head is not None
    field_name = "result_artifact_refs" if category == "result" else "validation_artifact_refs"
    data = head.task.model_dump(mode="python")
    data[field_name] = [
        *data[field_name],
        ArtifactReference(artifact_id=artifact_id, scope=env.scope).model_dump(mode="python"),
    ]
    data["updated_at"] = max(head.task.updated_at, record.created_at)
    chain.tasks.write_task(
        TaskWriteRequest(
            write_id=f"test.add.{artifact_id}",
            task=TaskRecord.model_validate(data),
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Declare a test artifact.",
            expected_revision=head.storage_revision,
        )
    )
    return record


# ---------------------------------------------------------------------------
# Outcome table
# ---------------------------------------------------------------------------

_PLAN = "c" * 64


def _table_allowed(state: str, run_state: str, outcome: str | None) -> bool:
    if state == "COMPLETED":
        return run_state == "COMPLETED" and outcome == "PASSED"
    if state == "FAILED":
        return (run_state == "FAILED" and outcome is None) or (
            run_state == "COMPLETED" and outcome == "FAILED"
        )
    return state == "CANCELLED" and run_state == "CANCELLED" and outcome is None


@pytest.mark.parametrize(
    ("state", "run_state", "outcome"),
    tuple(
        product(
            ("COMPLETED", "FAILED", "CANCELLED"),
            ("COMPLETED", "FAILED", "CANCELLED"),
            (None, "PASSED", "FAILED"),
        )
    ),
)
def test_closure_outcome_table_is_exact(state: str, run_state: str, outcome: str | None) -> None:
    config = make_config()
    scope = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.publish")
    report_ref = ArtifactReference(artifact_id="artifact.report", scope=scope)
    task = make_journal_task(
        config,
        state=state,
        updated_at=BASE + timedelta(minutes=9),
        finished_at=BASE + timedelta(minutes=9),
        validation_artifact_refs=(report_ref,),
    )
    evaluation = (
        None
        if outcome is None
        else TaskClosureEvaluation(
            report_ref=report_ref,
            report_sha256="d" * 64,
            plan_sha256=_PLAN,
            outcome=outcome,  # type: ignore[arg-type]
        )
    )
    closure = TaskClosureEvidence(
        run_storage_revision=2,
        run_state=run_state,  # type: ignore[arg-type]
        attempt_id="attempt.publish",
        invocation_fingerprint="e" * 64,
        evaluation=evaluation,
    )
    if _table_allowed(state, run_state, outcome):
        validate_task_shape(
            task, scope, initial=False, closure=closure, evaluation_plan_sha256=_PLAN
        )
    else:
        with pytest.raises(TaskStoreConflict):
            validate_task_shape(
                task, scope, initial=False, closure=closure, evaluation_plan_sha256=_PLAN
            )


# ---------------------------------------------------------------------------
# Accepted closures from real facts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "state", "run_state", "outcome"),
    (
        ("passed", "COMPLETED", "COMPLETED", "PASSED"),
        ("badbytes", "FAILED", "COMPLETED", "FAILED"),
        ("failed", "FAILED", "FAILED", None),
        ("cancelled", "CANCELLED", "CANCELLED", None),
    ),
)
def test_real_chains_close_with_exact_evidence_and_survive_reopen(
    tmp_path: Path, kind: str, state: str, run_state: str, outcome: str | None
) -> None:
    chain = build_chain(tmp_path, kind)
    env = chain.env
    task_before = head_task(env)
    run = head_bundle(env)
    request = closing_request(chain)
    receipt = chain.tasks.write_task(request)

    stored = receipt.stored
    assert stored.storage_revision == task_before.storage_revision + 1
    assert stored.task.state == state
    assert stored.task.finished_at == stored.task.updated_at
    assert stored.task.updated_at == max(task_before.task.updated_at, run.bundle.run.updated_at)
    assert stored.task.result_artifact_refs == task_before.task.result_artifact_refs
    assert stored.task.validation_artifact_refs == task_before.task.validation_artifact_refs
    closure = stored.closure
    assert closure is not None
    assert closure.run_storage_revision == run.storage_revision
    assert closure.run_state == run_state
    assert closure.attempt_id == "attempt.publish"
    receipt_fingerprint = stored_invocation(env).receipt.fingerprint  # type: ignore[union-attr]
    assert closure.invocation_fingerprint == receipt_fingerprint
    if outcome is None:
        assert closure.evaluation is None
    else:
        assert closure.evaluation is not None
        assert closure.evaluation.outcome == outcome
        assert closure.evaluation.plan_sha256 == env.evaluation_plan.plan_sha256
        assert closure.evaluation.report_ref == chain.report.reference
        assert closure.evaluation.report_sha256 == chain.report.record.content_sha256

    # Exact replay after reopen, every read path, and the Run head left untouched.
    reopened = open_tasks(env)
    assert reopened.write_task(request) == receipt
    assert reopened.get_task(KEY) == stored
    assert reopened.get_task_revision(KEY, stored.storage_revision) == receipt
    assert reopened.get_task_revision(KEY, 1) is not None
    assert head_bundle(env) == run
    replay_other = request.model_copy(update={"reason": "A different closing reason."})
    with pytest.raises(TaskStoreConflict):
        reopened.write_task(replay_other)


@pytest.mark.parametrize("via", ("RECOVERING",))
def test_recovering_task_may_close(tmp_path: Path, via: str) -> None:
    chain = build_chain(tmp_path, "passed")
    transition_task(chain.env, via)
    assert close(chain).stored.task.state == "COMPLETED"


# ---------------------------------------------------------------------------
# Lifecycle rules
# ---------------------------------------------------------------------------


def test_closure_on_nonterminal_writes_is_rejected(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    before = snapshot_task_journal(chain)
    head = before[0]
    closure = make_evidence(chain)
    for state in ("RUNNING", "RECOVERING", "WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL"):
        data = head.task.model_dump(mode="python")
        data.update(state=state, updated_at=head.task.updated_at + timedelta(seconds=1))
        request = TaskWriteRequest(
            write_id=f"test.nonterminal.{state.lower()}",
            task=TaskRecord.model_validate(data),
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            closure=closure,
            reason="Closure on a nonterminal write.",
            expected_revision=head.storage_revision,
        )
        with pytest.raises(TaskStoreConflict):
            chain.tasks.write_task(request)
    assert snapshot_task_journal(chain) == before


def test_terminal_writes_after_attachment_require_closure(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    before = snapshot_task_journal(chain)
    for state in ("COMPLETED", "FAILED", "CANCELLED"):
        request = closing_request(chain, state, make_evidence(chain))
        bare = request.model_copy(update={"closure": None})
        with pytest.raises(TaskStoreConflict):
            chain.tasks.write_task(bare)
    assert snapshot_task_journal(chain) == before


def test_pre_attachment_terminal_writes_stay_closure_free(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True, start=False)
    assert env.driver is not None
    tasks = open_tasks(env)
    head = tasks.get_task(KEY)
    assert head is not None
    finished = head.task.updated_at + timedelta(seconds=1)
    data = head.task.model_dump(mode="python")
    data.update(state="FAILED", updated_at=finished, finished_at=finished)
    closure = TaskClosureEvidence(
        run_storage_revision=1,
        run_state="FAILED",
        attempt_id="attempt.publish",
        invocation_fingerprint="f" * 64,
    )
    common: dict[str, Any] = {
        "task": TaskRecord.model_validate(data),
        "current_run": None,
        "evaluation_plan_sha256": head.evaluation_plan_sha256,
        "reason": "Fail before the Run starts.",
        "expected_revision": head.storage_revision,
    }
    with pytest.raises(TaskStoreConflict):
        tasks.write_task(TaskWriteRequest(write_id="test.pre.closure", closure=closure, **common))
    assert tasks.get_task(KEY) == head
    receipt = tasks.write_task(TaskWriteRequest(write_id="test.pre.plain", **common))
    assert receipt.stored.task.state == "FAILED"
    assert receipt.stored.closure is None


def test_waiting_task_must_resume_before_closing(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    transition_task(chain.env, "WAITING_FOR_QUOTA")
    before = snapshot_task_journal(chain)
    with pytest.raises(TaskStoreConflict):
        close(chain)
    assert snapshot_task_journal(chain) == before
    transition_task(chain.env, "RUNNING")
    assert close(chain).stored.task.state == "COMPLETED"


def test_closing_write_cannot_change_references(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    before = snapshot_task_journal(chain)
    head = before[0]
    extra = ArtifactReference(artifact_id="artifact.result", scope=chain.env.scope)
    request = closing_request(
        chain, validation_artifact_refs=(*head.task.validation_artifact_refs, extra)
    )
    with pytest.raises(TaskStoreConflict):
        chain.tasks.write_task(request)
    assert snapshot_task_journal(chain) == before


def test_closing_chronology(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    before = snapshot_task_journal(chain)
    head = before[0]
    run_updated = head_bundle(chain.env).bundle.run.updated_at
    assert run_updated > head.task.updated_at
    # Not before the pinned Run revision.
    with pytest.raises(TaskStoreConflict):
        chain.tasks.write_task(closing_request(chain, stamp=head.task.updated_at))
    # Not before the previous Task update.
    with pytest.raises(TaskStoreConflict):
        chain.tasks.write_task(
            closing_request(chain, stamp=head.task.updated_at - timedelta(seconds=1))
        )
    # finished_at must equal updated_at.
    request = closing_request(chain)
    data = request.task.model_dump(mode="python")
    data["finished_at"] = run_updated - timedelta(microseconds=1)
    skewed = request.model_copy(update={"task": TaskRecord.model_validate(data)})
    with pytest.raises(TaskStoreConflict):
        chain.tasks.write_task(skewed)
    assert snapshot_task_journal(chain) == before
    assert chain.tasks.write_task(request).stored.task.updated_at == run_updated


def test_stored_chronology_violation_is_corruption_on_every_read(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    request = closing_request(chain)
    receipt = chain.tasks.write_task(request)
    early = receipt.stored.task.updated_at - timedelta(microseconds=1)
    forged_task = request.task.model_copy(update={"updated_at": early, "finished_at": early})
    replace_closing_revision(chain, receipt, request.model_copy(update={"task": forged_task}))
    assert_corrupt_everywhere(
        chain.tasks, request, receipt.stored.storage_revision, "precedes the pinned Run"
    )


def test_terminal_closed_task_is_immutable_and_replay_is_exact(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    request = closing_request(chain)
    receipt = chain.tasks.write_task(request)
    revision = receipt.stored.storage_revision
    closed = receipt.stored
    for state in ("RUNNING", "RECOVERING", "FAILED", "COMPLETED", "CANCELLED"):
        data = closed.task.model_dump(mode="python")
        data["state"] = state
        data["updated_at"] = closed.task.updated_at + timedelta(seconds=1)
        data["finished_at"] = (
            data["updated_at"] if state in {"FAILED", "COMPLETED", "CANCELLED"} else None
        )
        change = TaskWriteRequest(
            write_id=f"test.after.{state.lower()}",
            task=TaskRecord.model_validate(data),
            current_run=closed.current_run,
            evaluation_plan_sha256=closed.evaluation_plan_sha256,
            closure=closed.closure if state in {"FAILED", "COMPLETED", "CANCELLED"} else None,
            reason="Change a closed Task.",
            expected_revision=revision,
        )
        with pytest.raises(TaskStoreConflict):
            chain.tasks.write_task(change)
    # A same-state write with the same facts is also unsupported.
    again = request.model_copy(update={"write_id": "test.again", "expected_revision": revision})
    with pytest.raises(TaskStoreConflict):
        chain.tasks.write_task(again)
    assert chain.tasks.get_task(KEY) == closed
    assert chain.tasks.write_task(request) == receipt


# ---------------------------------------------------------------------------
# Binding violations: write (typed error, no mutation) and stored data (corruption)
# ---------------------------------------------------------------------------


class ViewExecution:
    """Delegating execution store that returns altered Run facts to the Task store."""

    def __init__(
        self,
        inner: Any,
        mutate: Callable[[dict[str, Any]], None] | None = None,
        *,
        hide_revision: bool = False,
        with_revisions: bool = True,
    ) -> None:
        self._inner = inner
        self._mutate = mutate
        self._hide_revision = hide_revision
        if with_revisions:
            self.get_run_revision = self._get_run_revision

    def _viewed(self, stored: StoredExecutionBundle) -> StoredExecutionBundle:
        if self._mutate is None:
            return stored
        data = stored.bundle.model_dump(mode="python")
        self._mutate(data)
        return StoredExecutionBundle(
            storage_revision=stored.storage_revision, bundle=ExecutionBundle.model_validate(data)
        )

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
        stored = self._inner.get_run_bundle(scope)
        return None if stored is None else self._viewed(stored)

    def _get_run_revision(self, scope: RunScope, revision: int) -> ExecutionWriteReceipt | None:
        receipt = self._inner.get_run_revision(scope, revision)
        if receipt is None or self._hide_revision:
            return None
        return ExecutionWriteReceipt(
            write_id=receipt.write_id,
            stored=self._viewed(receipt.stored),
            committed_at=receipt.committed_at,
        )

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        found: ArtifactRecord | None = self._inner.get_artifact(reference)
        return found

    def write_run_bundle(self, request: Any) -> Any:
        return self._inner.write_run_bundle(request)


class ViewInvocations:
    """Delegating invocation history that returns an altered retained record."""

    def __init__(
        self,
        inner: Any,
        mutate: Callable[[dict[str, Any]], None] | None = None,
        *,
        hide: bool = False,
    ) -> None:
        self._inner = inner
        self._mutate = mutate
        self._hide = hide

    def get_invocation_for_attempt(
        self, scope: RunScope, attempt_id: str
    ) -> ProviderInvocationRecord | None:
        record: ProviderInvocationRecord | None = self._inner.get_invocation_for_attempt(
            scope, attempt_id
        )
        if record is None or self._hide:
            return None
        if self._mutate is None:
            return record
        data = record.model_dump(mode="python")
        self._mutate(data)
        return ProviderInvocationRecord.model_validate(data)


def _exec(mutation: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    return {"exec_mutate": mutation}


def _inv(mutation: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    return {"inv_mutate": mutation, "follow_fingerprint": True}


def _run_state_differs(data: dict[str, Any]) -> None:
    data["run"]["state"] = "CANCELLED"


def _attempt_outcome_differs(data: dict[str, Any]) -> None:
    data["attempts"][0]["outcome"] = "CANCELLED"


def _step_state_differs(data: dict[str, Any]) -> None:
    data["steps"][0]["state"] = "CANCELLED"


def _second_attempt(data: dict[str, Any]) -> None:
    second = dict(data["attempts"][0])
    second.update(attempt_id="attempt.second", attempt_number=2)
    data["attempts"] = [*data["attempts"], second]


def _attempt_finish_shifted(data: dict[str, Any]) -> None:
    data["attempts"][0]["finished_at"] -= timedelta(microseconds=1)


def _attempt_start_shifted(data: dict[str, Any]) -> None:
    data["attempts"][0]["started_at"] -= timedelta(microseconds=1)


def _extra_artifact(data: dict[str, Any]) -> None:
    digest = hashlib.sha256(b"undeclared").hexdigest()
    record = ArtifactRecord(
        artifact_id="artifact.undeclared",
        scope=RunScope.model_validate(data["run"]["scope"]),
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=10,
        media_type="text/plain",
        created_at=data["run"]["created_at"],
    )
    data["artifacts"] = [*data["artifacts"], record.model_dump(mode="python")]


def _drop_report(data: dict[str, Any]) -> None:
    data["artifacts"] = [
        item for item in data["artifacts"] if item["artifact_id"] != "artifact.report"
    ]


def _report_record_digest_differs(data: dict[str, Any]) -> None:
    for item in data["artifacts"]:
        if item["artifact_id"] == "artifact.report":
            item["content_sha256"] = "0" * 64
            item["locator"] = artifact_locator("0" * 64)


def _report_record_oversized(data: dict[str, Any]) -> None:
    for item in data["artifacts"]:
        if item["artifact_id"] == "artifact.report":
            item["byte_count"] = 1_048_577


def _invocation_dispatched(data: dict[str, Any]) -> None:
    data["phase"] = "DISPATCHED"
    data["receipt"] = None


def _result_failed_over_succeeded(data: dict[str, Any]) -> None:
    exchange = data["receipt"]["response"]["exchange"]
    exchange["result"]["outcome"] = "FAILED"
    for event in exchange["events"]:
        if event["payload"]["kind"] == "TERMINAL":
            event["payload"]["outcome"] = "FAILED"


def _process_not_terminated(data: dict[str, Any]) -> None:
    data["receipt"]["response"]["exchange"]["result"]["process_terminated"] = False


def _effects_unknown(data: dict[str, Any]) -> None:
    data["receipt"]["response"]["exchange"]["result"]["effects"] = "UNKNOWN"


def _evaluation_change(**changes: Any) -> Callable[[TaskClosureEvidence], TaskClosureEvidence]:
    def apply(closure: TaskClosureEvidence) -> TaskClosureEvidence:
        assert closure.evaluation is not None
        return closure.model_copy(
            update={"evaluation": closure.evaluation.model_copy(update=changes)}
        )

    return apply


def _closure_change(**changes: Any) -> Callable[[TaskClosureEvidence], TaskClosureEvidence]:
    return lambda closure: closure.model_copy(update=changes)


@dataclass(frozen=True)
class Violation:
    kind: str
    message: str
    stored_message: str | None = None
    write_error: type[Exception] = TaskReferenceError
    exec_mutate: Callable[[dict[str, Any]], None] | None = None
    inv_mutate: Callable[[dict[str, Any]], None] | None = None
    hide_revision: bool = False
    hide_invocation: bool = False
    follow_fingerprint: bool = False
    evidence: Callable[[TaskClosureEvidence], TaskClosureEvidence] | None = None
    state: str | None = None


VIOLATIONS: dict[str, Violation] = {
    # Binding 1: Run revision.
    "b1-revision-missing": Violation(
        "failed", "pinned Run revision is missing", hide_revision=True
    ),
    "b1-run-state-differs": Violation(
        "failed", "pinned Run revision state does not match", **_exec(_run_state_differs)
    ),
    "b1-revision-number-differs": Violation(
        "failed",
        "pinned Run revision state does not match",
        evidence=_closure_change(run_storage_revision=1),
    ),
    # Binding 2: Step and Attempt shape.
    "b2-attempt-outcome-differs": Violation(
        "failed", "pinned Step or Attempt does not match", **_exec(_attempt_outcome_differs)
    ),
    "b2-step-state-differs": Violation(
        "failed", "pinned Step or Attempt does not match", **_exec(_step_state_differs)
    ),
    "b2-second-attempt": Violation(
        "failed", "exactly one Step and one Attempt", **_exec(_second_attempt)
    ),
    "b2-attempt-id-differs": Violation(
        "failed",
        "pinned Step or Attempt does not match",
        evidence=_closure_change(attempt_id="attempt.other"),
    ),
    # Binding 3: retained invocation.
    "b3-invocation-missing": Violation("failed", "no retained invocation", hide_invocation=True),
    "b3-invocation-not-received": Violation(
        "failed",
        "retained invocation does not match the closure",
        inv_mutate=_invocation_dispatched,
    ),
    "b3-fingerprint-differs": Violation(
        "failed",
        "retained invocation does not match the closure",
        evidence=_closure_change(invocation_fingerprint="0" * 64),
    ),
    "b3-succeeded-attempt-over-failed-receipt": Violation(
        "passed", "result does not match the Attempt", **_inv(_result_failed_over_succeeded)
    ),
    "b3-process-not-terminated": Violation(
        "failed", "result does not match the Attempt", **_inv(_process_not_terminated)
    ),
    "b3-effects-unknown": Violation(
        "failed", "result does not match the Attempt", **_inv(_effects_unknown)
    ),
    "b3-attempt-finish-differs": Violation(
        "cancelled", "result does not match the Attempt", **_exec(_attempt_finish_shifted)
    ),
    "b3-attempt-start-differs": Violation(
        "cancelled", "result does not match the Attempt", **_exec(_attempt_start_shifted)
    ),
    # Binding 4: declared artifacts.
    "b4-undeclared-artifact": Violation(
        "failed", "not declared by the Task", **_exec(_extra_artifact)
    ),
    # Binding 5: evaluation.
    "b5-claimed-passed-over-failed-report": Violation(
        "badbytes",
        "outcome does not match the report",
        write_error=TaskStoreConflict,
        evidence=_evaluation_change(outcome="PASSED"),
        state="COMPLETED",
    ),
    "b5-claimed-failed-over-passed-report": Violation(
        "passed",
        "outcome does not match the report",
        write_error=TaskStoreConflict,
        evidence=_evaluation_change(outcome="FAILED"),
        state="FAILED",
    ),
    "b5-report-digest-differs": Violation(
        "passed",
        "closure report is not in the pinned Run revision",
        evidence=_evaluation_change(report_sha256="0" * 64),
    ),
    "b5-plan-differs-from-pin": Violation(
        "passed",
        "plan does not match the Task evaluation pin",
        stored_message="unsupported transition",
        write_error=TaskStoreConflict,
        evidence=_evaluation_change(plan_sha256="b" * 64),
    ),
    "b5-report-not-a-validation-reference": Violation(
        "passed",
        "closure report is not a validation reference",
        stored_message="unsupported transition",
        write_error=TaskStoreConflict,
        evidence=lambda closure: closure.model_copy(
            update={
                "evaluation": closure.evaluation.model_copy(  # type: ignore[union-attr]
                    update={
                        "report_ref": ArtifactReference(
                            artifact_id="artifact.result",
                            scope=closure.evaluation.report_ref.scope,  # type: ignore[union-attr]
                        )
                    }
                )
            }
        ),
    ),
    "b5-report-missing-from-run-revision": Violation(
        "passed", "closure report is not in the pinned Run revision", **_exec(_drop_report)
    ),
    "b5-report-record-oversized": Violation(
        "passed",
        "exceeds the 1 MiB report bound",
        **_exec(_report_record_oversized),
    ),
    "b5-report-record-digest-differs": Violation(
        "passed",
        "closure report is not in the pinned Run revision",
        **_exec(_report_record_digest_differs),
    ),
}


def _view(chain: Chain, case: Violation) -> SQLiteTaskStore:
    env = chain.env
    return open_tasks(
        env,
        execution_store=ViewExecution(
            env.execution_store, case.exec_mutate, hide_revision=case.hide_revision
        ),
        invocation_history=ViewInvocations(
            env.invocation_store, case.inv_mutate, hide=case.hide_invocation
        ),
    )


def _violating_request(chain: Chain, view: SQLiteTaskStore, case: Violation) -> TaskWriteRequest:
    closure = make_evidence(chain)
    if case.follow_fingerprint:
        viewed = view._invocation_history.get_invocation_for_attempt(  # type: ignore[union-attr]
            chain.env.scope, "attempt.publish"
        )
        assert viewed is not None and viewed.receipt is not None
        closure = closure.model_copy(update={"invocation_fingerprint": viewed.receipt.fingerprint})
    if case.evidence is not None:
        closure = case.evidence(closure)
    return closing_request(chain, case.state, closure)


def assert_corrupt_everywhere(
    store: SQLiteTaskStore, request: TaskWriteRequest, revision: int, message: str | None = None
) -> None:
    with pytest.raises(StorageCorruptionError, match=message):
        store.get_task(KEY)
    with pytest.raises(StorageCorruptionError, match=message):
        store.get_task_revision(KEY, revision)
    with pytest.raises(StorageCorruptionError, match=message):
        store.get_task_revision(KEY, 1)
    with pytest.raises(StorageCorruptionError, match=message):
        store.write_task(request)


@pytest.mark.parametrize("name", tuple(VIOLATIONS))
def test_binding_violation_on_write_gives_a_typed_error_and_no_mutation(
    tmp_path: Path, name: str
) -> None:
    case = VIOLATIONS[name]
    chain = build_chain(tmp_path, case.kind)
    before = snapshot_task_journal(chain)
    view = _view(chain, case)
    request = _violating_request(chain, view, case)
    with pytest.raises(case.write_error, match=case.message):
        view.write_task(request)
    assert snapshot_task_journal(chain) == before
    # The clean evidence is still accepted afterwards: nothing was half-written.
    assert chain.tasks.write_task(closing_request(chain)).stored.closure is not None


@pytest.mark.parametrize("name", tuple(VIOLATIONS))
def test_binding_violation_in_stored_data_is_corruption_on_every_read(
    tmp_path: Path, name: str
) -> None:
    case = VIOLATIONS[name]
    chain = build_chain(tmp_path, case.kind)
    clean = closing_request(chain)
    receipt = chain.tasks.write_task(clean)
    revision = receipt.stored.storage_revision
    assert chain.tasks.get_task(KEY) == receipt.stored
    view = _view(chain, case)
    forged = _violating_request(chain, view, case).model_copy(
        update={"expected_revision": clean.expected_revision}
    )
    if forged != clean:
        replace_closing_revision(chain, receipt, forged)
    assert_corrupt_everywhere(view, clean, revision, case.stored_message or case.message)


def _bump_run(data: dict[str, Any]) -> None:
    later = data["run"]["updated_at"] + timedelta(seconds=1)
    data["run"]["updated_at"] = later
    data["task"]["updated_at"] = max(data["task"]["updated_at"], later)


def test_run_head_must_equal_the_pinned_revision_on_write_only(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    before = snapshot_task_journal(chain)
    stale = closing_request(chain)
    rewrite_run(
        chain.env,
        _bump_run,
    )
    with pytest.raises(TaskReferenceError):
        chain.tasks.write_task(stale)
    assert snapshot_task_journal(chain) == before
    current = closing_request(chain)
    assert current.closure is not None and current.closure.run_storage_revision == (
        stale.closure.run_storage_revision + 1  # type: ignore[union-attr]
    )
    receipt = chain.tasks.write_task(current)
    # Later Run revisions do not invalidate a stored closure that pins an earlier one.
    rewrite_run(
        chain.env,
        _bump_run,
    )
    assert chain.tasks.get_task(KEY) == receipt.stored
    assert chain.tasks.write_task(current) == receipt


def test_report_bound_to_other_task_input_is_rejected(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    add_artifact(chain, "artifact.second", b"a second result", "result")
    before = snapshot_task_journal(chain)
    with pytest.raises(TaskReferenceError, match="not bound to this Task input"):
        close(chain)
    assert snapshot_task_journal(chain) == before


# ---------------------------------------------------------------------------
# Report byte classes (R2-3)
# ---------------------------------------------------------------------------


def test_undecodable_report_is_reference_on_write_and_corruption_on_read(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    junk = b"this is not an evaluation report"
    record = add_artifact(chain, "artifact.junk", junk, "validation")
    junk_ref = ArtifactReference(artifact_id="artifact.junk", scope=chain.env.scope)
    evaluation = make_evidence(chain).evaluation
    assert evaluation is not None
    forged_evidence = make_evidence(
        chain,
        evaluation=evaluation.model_copy(
            update={"report_ref": junk_ref, "report_sha256": record.content_sha256}
        ),
    )
    before = snapshot_task_journal(chain)
    with pytest.raises(TaskReferenceError, match="cannot be decoded"):
        close(chain, closure=forged_evidence)
    assert snapshot_task_journal(chain) == before

    clean = closing_request(chain)
    receipt = chain.tasks.write_task(clean)
    replace_closing_revision(chain, receipt, closing_request_like(clean, forged_evidence))
    assert_corrupt_everywhere(
        chain.tasks, clean, receipt.stored.storage_revision, "cannot be decoded"
    )


def closing_request_like(clean: TaskWriteRequest, closure: TaskClosureEvidence) -> TaskWriteRequest:
    return clean.model_copy(update={"closure": closure})


def _report_content_row(chain: Chain) -> tuple[Path, str]:
    return chain.env.paths["artifacts"], chain.report.reference.artifact_id


def test_missing_report_bytes_are_unavailable_on_write_and_read(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    path, artifact_id = _report_content_row(chain)
    edit_database(path, "DELETE FROM artifact_contents WHERE artifact_id=?", (artifact_id,))
    before = snapshot_task_journal(chain)
    with pytest.raises(StorageUnavailable, match="content is missing"):
        close(chain)
    assert snapshot_task_journal(chain) == before


def test_missing_report_bytes_after_closure_are_unavailable_on_every_read(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    request = closing_request(chain)
    receipt = chain.tasks.write_task(request)
    path, artifact_id = _report_content_row(chain)
    edit_database(path, "DELETE FROM artifact_contents WHERE artifact_id=?", (artifact_id,))
    revision = receipt.stored.storage_revision
    with pytest.raises(StorageUnavailable, match="content is missing"):
        chain.tasks.get_task(KEY)
    with pytest.raises(StorageUnavailable, match="content is missing"):
        chain.tasks.get_task_revision(KEY, revision)
    with pytest.raises(StorageUnavailable, match="content is missing"):
        chain.tasks.write_task(request)


def test_corrupt_report_bytes_are_corruption_on_write_and_read(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    path, artifact_id = _report_content_row(chain)
    row = sqlite3.connect(path).execute(
        "SELECT content FROM artifact_contents WHERE artifact_id=?", (artifact_id,)
    )
    original = bytes(row.fetchone()[0])
    flipped = bytes([original[0] ^ 1]) + original[1:]
    edit_database(
        path, "UPDATE artifact_contents SET content=? WHERE artifact_id=?", (flipped, artifact_id)
    )
    before = snapshot_task_journal(chain)
    request = closing_request(chain)
    with pytest.raises(StorageCorruptionError, match="digest does not match"):
        chain.tasks.write_task(request)
    assert snapshot_task_journal(chain) == before
    # Restore, close, corrupt again: every read path reports corruption.
    edit_database(
        path, "UPDATE artifact_contents SET content=? WHERE artifact_id=?", (original, artifact_id)
    )
    receipt = chain.tasks.write_task(request)
    edit_database(
        path, "UPDATE artifact_contents SET content=? WHERE artifact_id=?", (flipped, artifact_id)
    )
    assert_corrupt_everywhere(
        chain.tasks, request, receipt.stored.storage_revision, "digest does not match"
    )


def test_direct_execution_and_invocation_edits_are_corruption(tmp_path: Path) -> None:
    for target, statement in (
        (
            "execution",
            "UPDATE write_receipts SET receipt_json=replace(receipt_json,'FAILED','CANCELLED')",
        ),
        (
            "invocations",
            "UPDATE invocations SET record_json=replace(record_json,'NONE','COMPLETE')",
        ),
    ):
        chain = build_chain(tmp_path / target, "failed")
        request = closing_request(chain)
        receipt = chain.tasks.write_task(request)
        edit_database(chain.env.paths[target], statement)
        assert_corrupt_everywhere(chain.tasks, request, receipt.stored.storage_revision)


# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------

_MISSING_PORTS: dict[str, dict[str, Any]] = {
    "invocation history": {"invocation_history": None},
    "content store": {"content_store": None},
    "run revision history": {"execution_store": "no-revisions"},
}


def _without_ports(chain: Chain, name: str) -> SQLiteTaskStore:
    overrides = dict(_MISSING_PORTS[name])
    if overrides.get("execution_store") == "no-revisions":
        overrides["execution_store"] = ViewExecution(
            chain.env.execution_store, with_revisions=False
        )
    return open_tasks(chain.env, **overrides)


@pytest.mark.parametrize("name", tuple(_MISSING_PORTS))
def test_closing_write_without_a_closure_port_is_a_typed_error(tmp_path: Path, name: str) -> None:
    chain = build_chain(tmp_path, "passed")
    before = snapshot_task_journal(chain)
    store = _without_ports(chain, name)
    with pytest.raises(TaskClosurePortsMissing, match="closure evidence needs"):
        store.write_task(closing_request(chain))
    assert snapshot_task_journal(chain) == before


@pytest.mark.parametrize("name", tuple(_MISSING_PORTS))
def test_closed_chain_without_a_closure_port_is_a_typed_error_on_every_read(
    tmp_path: Path, name: str
) -> None:
    chain = build_chain(tmp_path, "passed")
    request = closing_request(chain)
    receipt = chain.tasks.write_task(request)
    store = _without_ports(chain, name)
    revision = receipt.stored.storage_revision
    with pytest.raises(TaskClosurePortsMissing):
        store.get_task(KEY)
    with pytest.raises(TaskClosurePortsMissing):
        store.get_task_revision(KEY, revision)
    with pytest.raises(TaskClosurePortsMissing):
        store.get_task_revision(KEY, 1)
    with pytest.raises(TaskClosurePortsMissing):
        store.write_task(request)
    # The default store of the offline fixtures has no closure ports at all.
    with pytest.raises(TaskClosurePortsMissing):
        chain.env.task_store.get_task(KEY)


def test_closure_free_chains_need_no_closure_ports(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    plain = chain.env.task_store
    head = plain.get_task(KEY)
    assert head is not None and head.closure is None
    assert head.task.state == "RUNNING"
    assert plain.get_task_revision(KEY, head.storage_revision) is not None
    # A closure-free write still works through the port-less store.
    transition = head.task.model_copy(
        update={"state": "RECOVERING", "updated_at": head.task.updated_at + timedelta(seconds=1)}
    )
    receipt = plain.write_task(
        TaskWriteRequest(
            write_id="test.plain.recovering",
            task=TaskRecord.model_validate(transition.model_dump(mode="python")),
            current_run=head.current_run,
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Recover without closure ports.",
            expected_revision=head.storage_revision,
        )
    )
    assert receipt.stored.closure is None


# ---------------------------------------------------------------------------
# A bound report whose decoded plan differs from the claimed (and pinned) plan
# ---------------------------------------------------------------------------


def _other_plan_report_fixture(chain: Chain) -> tuple[TaskClosureEvidence, Any]:
    """Publish a decodable report made from another plan and claim the Task's pinned plan."""
    env = chain.env
    head = chain.tasks.get_task(KEY)
    assert head is not None
    first = env.evaluation_plan.expectations[0]
    other_plan = env.evaluation_plan.model_copy(
        update={
            "expectations": (
                first.model_copy(update={"expected_byte_count": first.expected_byte_count + 1}),
            )
        }
    )
    assert other_plan.plan_sha256 != env.evaluation_plan.plan_sha256
    report = evaluate_fixture_task(
        head.task,
        other_plan,
        env.execution_store,
        env.content_store,
        evaluated_at=REPORT_AT + timedelta(minutes=1),
        fixture_test_only=True,
    )
    assert report.outcome == "FAILED"
    content = encode_evaluation_report(report)
    record = add_artifact(chain, "artifact.otherplan", content, "validation")
    evidence = make_evidence(
        chain,
        evaluation=TaskClosureEvaluation(
            report_ref=ArtifactReference(artifact_id="artifact.otherplan", scope=env.scope),
            report_sha256=record.content_sha256,
            plan_sha256=env.evaluation_plan.plan_sha256,
            outcome="FAILED",
        ),
    )
    return evidence, report


def test_report_decoded_plan_differing_from_the_claimed_plan_is_rejected_on_write(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    evidence, report = _other_plan_report_fixture(chain)
    assert evidence.evaluation is not None
    assert report.plan_sha256 != evidence.evaluation.plan_sha256
    before = snapshot_task_journal(chain)
    with pytest.raises(TaskStoreConflict, match="plan does not match the report"):
        chain.tasks.write_task(closing_request(chain, "FAILED", evidence))
    assert snapshot_task_journal(chain) == before


def test_stored_report_decoded_plan_differing_from_the_claimed_plan_is_corruption(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    evidence, _ = _other_plan_report_fixture(chain)
    clean = closing_request(chain)
    receipt = chain.tasks.write_task(clean)
    forged = closing_request(chain, "FAILED", evidence).model_copy(
        update={"expected_revision": clean.expected_revision}
    )
    replace_closing_revision(chain, receipt, forged)
    assert_corrupt_everywhere(
        chain.tasks, clean, receipt.stored.storage_revision, "plan does not match the report"
    )


def test_task_store_migration_rolls_back_when_closure_history_is_missing(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    closed = close(chain)
    assert closed.stored.closure is not None
    downgrade_task_store_to_v1(chain.path)
    before = chain.path.read_bytes()
    assert chain.env.driver is not None

    class MissingInvocationHistory:
        def get_invocation_for_attempt(self, scope: RunScope, attempt_id: str) -> None:
            return None

    with pytest.raises(StorageCorruptionError):
        migrate_task_store_v1_to_v2(
            chain.path,
            chain.env.driver.configuration_store,
            chain.env.execution_store,
            invocation_history=MissingInvocationHistory(),
            content_store=chain.env.content_store,
        )
    assert chain.path.read_bytes() == before
    with sqlite3.connect(chain.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1


def test_run_state_attempt_outcome_mapping_is_read_only() -> None:
    assert dict(RUN_STATE_ATTEMPT_OUTCOME) == {
        "COMPLETED": "SUCCEEDED",
        "FAILED": "FAILED",
        "CANCELLED": "CANCELLED",
    }
    with pytest.raises(TypeError):
        RUN_STATE_ATTEMPT_OUTCOME["COMPLETED"] = "FAILED"  # type: ignore[index]
