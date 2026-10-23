"""M1-04k acceptance: the fixture-gated Task closure coordinator over real SQLite stores.

Chains come from the real offline bridge, the M1-04h publisher and the M1-04i projector. The
journal (M1-04j) verifies every closing write itself; these tests exercise the coordinator's own
eligibility, recomputation, idempotence and recovery rules around it.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from closure_fixtures import (
    EXPECTED_RUN_STATE,
    EXPECTED_STATE,
    Chain,
    add_raw_artifact,
    build_chain,
    encode,
    evaluate,
    fabricate_report,
    open_tasks,
    other_plan,
    store_fingerprint,
)
from test_run_terminal_projection import (
    REPORT_AT,
    RESULT_BYTES,
    AdapterCounter,
    ExplodingStore,
    allow_action,
    fixed_clock,
    head_bundle,
    make_env,
    make_record,
    make_report,
    project,
    rewrite_run,
    stored_invocation,
    transition_task,
)

import agent_harness.core as core
import agent_harness.core.task_closure as task_closure_module
from agent_harness.contracts import TaskRecord
from agent_harness.core import (
    ArtifactPublicationIneligible,
    EvaluationValidationError,
    TaskClosure,
    TaskClosureConflict,
    TaskClosureError,
    TaskClosureInconsistentEvidence,
    TaskClosureIneligible,
    close_task,
    is_terminal_projection_fixed_point,
    publish_evaluation_report,
    publish_result_artifact,
)
from agent_harness.core.evaluation import evaluate_fixture_task
from agent_harness.providers import FakeProviderAdapter
from agent_harness.state import (
    StorageCorruptionError,
    StorageUnavailable,
    StoredTaskRecord,
    TaskClosureEvidence,
    TaskClosurePortsMissing,
    TaskKey,
    TaskStoreConflict,
    TaskWriteReceipt,
    TaskWriteRequest,
)

WORKER = Path(__file__).resolve().parent.parent / "task_closure_crash_worker.py"
MISSING_KEY = TaskKey(project_id="project.publish", task_id="task.missing")
KINDS = ("passed", "badbytes", "failed", "cancelled")


class RecordingTasks:
    """Delegating Task store that records writes and can run a hook just before a write."""

    def __init__(self, inner: Any, before_write: Callable[[], object] | None = None) -> None:
        self.inner = inner
        self.before_write = before_write
        self.requests: list[TaskWriteRequest] = []

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        result: StoredTaskRecord | None = self.inner.get_task(key)
        return result

    def get_task_revision(self, key: TaskKey, revision: int) -> TaskWriteReceipt | None:
        result: TaskWriteReceipt | None = self.inner.get_task_revision(key, revision)
        return result

    def write_task(self, request: TaskWriteRequest) -> TaskWriteReceipt:
        self.requests.append(request)
        if self.before_write is not None:
            self.before_write()
        receipt: TaskWriteReceipt = self.inner.write_task(request)
        return receipt


class NoPinTasks(RecordingTasks):
    """Delegating view that hides the evaluation plan pin of the Task head."""

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        head = super().get_task(key)
        return None if head is None else head.model_copy(update={"evaluation_plan_sha256": None})


class WrongKeyTasks(RecordingTasks):
    """Delegating view whose head belongs to another Task."""

    def get_task(self, key: TaskKey) -> StoredTaskRecord | None:
        head = super().get_task(key)
        assert head is not None
        return head.model_copy(
            update={"task": head.task.model_copy(update={"task_id": "task.other"})}
        )


class EmptyContent:
    """Content store that has lost every byte."""

    def read_artifact(self, record: Any) -> None:
        return None


def evaluator_spy(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    real = evaluate_fixture_task

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(task_closure_module, "evaluate_fixture_task", spy)
    return calls


def forbid_evaluator(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the evaluator was called")

    monkeypatch.setattr(task_closure_module, "evaluate_fixture_task", forbidden)


def assert_ineligible(chain: Chain, match: str, **overrides: Any) -> None:
    snapshot = store_fingerprint(chain.env)
    with pytest.raises(TaskClosureIneligible, match=match):
        chain.close(**overrides)
    assert store_fingerprint(chain.env) == snapshot


def assert_inconsistent(chain: Chain, match: str) -> None:
    snapshot = store_fingerprint(chain.env)
    recording = RecordingTasks(chain.tasks)
    with pytest.raises(TaskClosureInconsistentEvidence, match=match):
        chain.close(task_store=recording)
    assert recording.requests == []
    assert store_fingerprint(chain.env) == snapshot
    assert chain.head().task.state == "RUNNING"


# ---------------------------------------------------------------------------
# Gate, inputs and API
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", (False, 1, "yes", None, 0))
def test_fixture_gate_precedes_every_store_call(flag: Any) -> None:
    store: Any = ExplodingStore()
    arguments: dict[str, Any] = {
        "task_store": store,
        "execution_store": store,
        "invocation_history": store,
        "content_store": store,
    }
    with pytest.raises(EvaluationValidationError, match="test-only"):
        close_task(MISSING_KEY, fixture_test_only=flag, **arguments)
    with pytest.raises(EvaluationValidationError, match="test-only"):
        close_task(MISSING_KEY, **arguments)


def test_invalid_key_is_rejected_before_any_store_call() -> None:
    store: Any = ExplodingStore()
    with pytest.raises(TypeError, match="TaskKey"):
        close_task(
            "task.publish",  # type: ignore[arg-type]
            task_store=store,
            execution_store=store,
            invocation_history=store,
            content_store=store,
            fixture_test_only=True,
        )


def test_error_hierarchy_exports_and_model_are_portable(tmp_path: Path) -> None:
    for error in (TaskClosureIneligible, TaskClosureInconsistentEvidence, TaskClosureConflict):
        assert issubclass(error, TaskClosureError)
        assert not issubclass(error, ValueError)
    assert core.close_task is close_task
    assert core.TaskClosure is TaskClosure
    chain = build_chain(tmp_path, "failed")
    closure = chain.close()
    assert TaskClosure.model_validate_json(closure.model_dump_json()) == closure
    for change in ({"status": "OTHER"}, {"task_state": "RUNNING"}, {"task_storage_revision": 0}):
        with pytest.raises(ValueError):
            TaskClosure.model_validate({**closure.model_dump(), **change})


# ---------------------------------------------------------------------------
# Accepted closures from real facts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_real_chains_close_with_exact_evidence_and_survive_reopen(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = build_chain(tmp_path, kind)
    env = chain.env
    before = chain.head()
    run = head_bundle(env)
    receipt = stored_invocation(env).receipt
    assert receipt is not None
    calls = evaluator_spy(monkeypatch)
    recording = RecordingTasks(chain.tasks)

    closure = chain.close(task_store=recording)

    assert closure.status == "CLOSED"
    assert closure.key == env.key
    assert closure.task_state == EXPECTED_STATE[kind]
    assert closure.task_storage_revision == before.storage_revision + 1
    evidence = closure.evidence
    assert evidence.run_storage_revision == run.storage_revision
    assert evidence.run_state == EXPECTED_RUN_STATE[kind]
    assert evidence.attempt_id == "attempt.publish"
    assert evidence.invocation_fingerprint == receipt.fingerprint
    if kind in {"passed", "badbytes"}:
        assert evidence.evaluation is not None
        assert evidence.evaluation.report_ref == chain.report.reference
        assert evidence.evaluation.report_sha256 == chain.report.record.content_sha256
        assert evidence.evaluation.plan_sha256 == env.evaluation_plan.plan_sha256
        assert evidence.evaluation.outcome == ("PASSED" if kind == "passed" else "FAILED")
        assert calls and all(call["fixture_test_only"] is True for call in calls)
        assert all(call["evaluated_at"] == before.task.updated_at for call in calls)
    else:
        assert evidence.evaluation is None
        assert calls == []

    # One closing write, changing only state, timestamps and closure.
    assert len(recording.requests) == 1
    head = chain.head()
    stamp = max(before.task.updated_at, run.bundle.run.updated_at)
    assert head.storage_revision == before.storage_revision + 1
    assert head.closure == evidence
    assert head.task.state == EXPECTED_STATE[kind]
    assert head.task.updated_at == head.task.finished_at == stamp
    assert head.current_run == before.current_run
    assert head.evaluation_plan_sha256 == before.evaluation_plan_sha256
    left = before.task.model_dump(mode="python")
    right = head.task.model_dump(mode="python")
    for data in (left, right):
        for name in ("state", "updated_at", "finished_at"):
            data.pop(name)
    assert left == right
    assert head_bundle(env) == run

    written = chain.tasks.get_task_revision(env.key, head.storage_revision)
    assert written is not None
    assert written.write_id.startswith("tc.") and written.write_id.index(".") <= 8
    assert written.reason == "Task closed from verified terminal Run evidence."
    assert recording.requests[0].write_id == written.write_id

    # The journal accepts the closure on reopen, history reads and exact replay.
    reopened = open_tasks(env)
    assert reopened.get_task(env.key) == head
    for revision in range(1, head.storage_revision + 1):
        item = reopened.get_task_revision(env.key, revision)
        assert item is not None and item.stored.storage_revision == revision
    assert reopened.write_task(recording.requests[0]) == written
    assert reopened.get_task(env.key) == head


def test_recovering_task_closes(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    transition_task(chain.env, "RECOVERING")
    closure = chain.close()
    assert closure.status == "CLOSED" and closure.task_state == "COMPLETED"
    assert chain.head().closure == closure.evidence


def test_a_waiting_task_stays_open_until_it_resumes_and_then_closes(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    for state in ("WAITING_FOR_QUOTA", "WAITING_FOR_APPROVAL"):
        transition_task(chain.env, state)
        assert_ineligible(chain, "does not permit closure")
        assert chain.head().task.state == state
        transition_task(chain.env, "RUNNING")
    assert chain.close().task_state == "COMPLETED"


# ---------------------------------------------------------------------------
# ALREADY_CLOSED and idempotence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_reinvocation_after_closure_is_a_noop_without_the_evaluator(
    tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = build_chain(tmp_path, kind)
    first = chain.close()
    snapshot = store_fingerprint(chain.env)
    forbid_evaluator(monkeypatch)
    for _ in range(2):
        again = chain.close()
        assert again.status == "ALREADY_CLOSED"
        assert again.task_state == first.task_state
        assert again.task_storage_revision == first.task_storage_revision
        assert again.evidence == first.evidence
        assert again.key == first.key
    assert chain.close(task_store=open_tasks(chain.env)).status == "ALREADY_CLOSED"
    assert store_fingerprint(chain.env) == snapshot


def test_a_terminal_head_that_differs_from_current_facts_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    chain.close()
    # The Run head moves after the closure; the pinned revision is no longer the Run head.
    add_raw_artifact(chain, "artifact.late", b"late bytes", category=None)
    assert_ineligible(chain, "not the revision pinned")


def test_terminal_task_without_closure_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True, start=False)
    head = env.task_store.get_task(env.key)
    assert head is not None
    data = head.task.model_dump(mode="python")
    stamp = head.task.updated_at + timedelta(seconds=1)
    data.update(state="CANCELLED", updated_at=stamp, finished_at=stamp)
    env.task_store.write_task(
        TaskWriteRequest(
            write_id="task.cancelled",
            task=TaskRecord.model_validate(data),
            evaluation_plan_sha256=head.evaluation_plan_sha256,
            reason="Cancel before the start.",
            expected_revision=head.storage_revision,
        )
    )
    snapshot = store_fingerprint(env)
    with pytest.raises(TaskClosureIneligible, match="without closure"):
        close_task(
            env.key,
            task_store=open_tasks(env),
            execution_store=env.execution_store,
            invocation_history=env.invocation_store,
            content_store=env.content_store,
            fixture_test_only=True,
        )
    assert store_fingerprint(env) == snapshot


# ---------------------------------------------------------------------------
# Ineligibility without writes
# ---------------------------------------------------------------------------


def test_missing_task_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    snapshot = store_fingerprint(chain.env)
    with pytest.raises(TaskClosureIneligible, match="does not exist"):
        close_task(MISSING_KEY, **chain.closer())
    assert store_fingerprint(chain.env) == snapshot


def test_pending_task_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed", start=False, publish_result=False, project_run=False)
    assert chain.head().task.state == "PENDING"
    assert_ineligible(chain, "does not permit closure")


def test_nonterminal_run_is_ineligible_and_the_task_stays_open(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed", project_run=False)
    assert head_bundle(chain.env).bundle.run.state == "PENDING"
    assert_ineligible(chain, "not terminal")
    assert chain.head().task.state == "RUNNING"
    # Projecting the Run is a separate step; afterwards the Task closes.
    assert project(chain.env).status == "PROJECTED"
    assert chain.close().status == "CLOSED"


def test_reconciliation_pending_run_is_ineligible(tmp_path: Path) -> None:
    env = make_env(tmp_path, driver=True)
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True, scenario="UNKNOWN_OUTCOME")
    asyncio.run(env.driver.run(env.plan, adapter, authorizer=allow_action))
    assert project(env).status == "NEEDS_RECONCILIATION"
    chain = Chain(env=env, kind="unknown", tasks=open_tasks(env))
    assert_ineligible(chain, "not terminal")
    assert chain.head().task.state == "RUNNING"


def test_terminal_run_that_is_not_the_projection_fixed_point_is_ineligible(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")

    def mutate(data: dict[str, Any]) -> None:
        run = data["run"]
        run["finished_at"] = run["finished_at"] + timedelta(seconds=1)
        run["updated_at"] = run["updated_at"] + timedelta(seconds=1)
        data["task"]["updated_at"] = max(data["task"]["updated_at"], run["updated_at"])

    rewrite_run(chain.env, mutate)
    assert_ineligible(chain, "projection of its retained receipt")
    assert chain.head().task.state == "RUNNING"


def test_run_artifact_not_declared_by_the_task_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    add_raw_artifact(chain, "artifact.undeclared", b"undeclared", category=None)
    assert_ineligible(chain, "not declared")


def test_completed_run_without_a_plan_pin_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    view = NoPinTasks(chain.tasks)
    assert_ineligible(chain, "no evaluation plan pin", task_store=view)
    assert view.requests == []


def test_completed_run_without_any_report_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False)
    assert chain.head().task.validation_artifact_refs == ()
    assert_ineligible(chain, "no fresh published evaluation report")
    assert chain.head().task.state == "RUNNING"


def test_completed_run_with_only_a_report_for_another_plan_is_ineligible(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False, project_run=False)
    stale = evaluate(chain, other_plan(chain))
    assert stale.plan_sha256 != chain.env.evaluation_plan.plan_sha256
    add_raw_artifact(chain, "artifact.stale", encode(stale), category="validation")
    assert project(chain.env).status == "PROJECTED"
    assert_ineligible(chain, "no fresh published evaluation report")


def test_completed_run_with_only_a_report_for_older_task_inputs_is_ineligible(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False, project_run=False)
    env = chain.env
    publish_evaluation_report(
        make_report(env),
        artifact_id="artifact.report",
        created_at=REPORT_AT,
        fixture_test_only=True,
        clock=fixed_clock,
        **chain.stores(),
    )
    # A second result artifact changes the Task inputs, so the published report goes stale.
    extra = b"a second result artifact\n"
    publish_result_artifact(
        make_record(env.scope, artifact_id="artifact.second", content=extra),
        extra,
        clock=fixed_clock,
        **chain.stores(),
    )
    assert project(env).status == "PROJECTED"
    assert_ineligible(chain, "no fresh published evaluation report")


@pytest.mark.parametrize("stale_first", (True, False))
def test_a_stale_report_is_not_selected_while_a_fresh_one_is(
    tmp_path: Path, stale_first: bool
) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False, project_run=False)
    env = chain.env
    stale = encode(evaluate(chain, other_plan(chain)))

    def add_stale_and_junk() -> None:
        add_raw_artifact(chain, "artifact.stale", stale, category="validation")
        add_raw_artifact(chain, "artifact.junk", b"not a report", category="validation")

    if stale_first:
        add_stale_and_junk()
    fresh = publish_evaluation_report(
        make_report(env),
        artifact_id="artifact.report",
        created_at=REPORT_AT,
        fixture_test_only=True,
        clock=fixed_clock,
        **chain.stores(),
    )
    if not stale_first:
        add_stale_and_junk()
    assert project(env).status == "PROJECTED"
    refs = chain.head().task.validation_artifact_refs
    assert len(refs) == 3
    assert (refs[0] == fresh.reference) is (not stale_first)

    closure = chain.close()

    assert closure.task_state == "COMPLETED"
    assert closure.evidence.evaluation is not None
    assert closure.evidence.evaluation.report_ref == fresh.reference
    assert chain.close().status == "ALREADY_CLOSED"


def test_the_last_fresh_report_is_selected(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False, project_run=False)
    env = chain.env
    first = make_report(env)
    publish_evaluation_report(
        first,
        artifact_id="artifact.first",
        created_at=REPORT_AT,
        fixture_test_only=True,
        clock=fixed_clock,
        **chain.stores(),
    )
    later = first.model_copy(update={"evaluated_at": REPORT_AT + timedelta(seconds=1)})
    second = publish_evaluation_report(
        later,
        artifact_id="artifact.second",
        created_at=REPORT_AT + timedelta(seconds=2),
        fixture_test_only=True,
        clock=fixed_clock,
        **chain.stores(),
    )
    assert project(env).status == "PROJECTED"
    closure = chain.close()
    assert closure.evidence.evaluation is not None
    assert closure.evidence.evaluation.report_ref == second.reference
    assert closure.task_state == "COMPLETED"


# ---------------------------------------------------------------------------
# Recomputation and fabricated reports
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "claim_pass"), (("badbytes", True), ("passed", False)))
def test_fabricated_report_bytes_are_inconsistent_evidence(
    tmp_path: Path, kind: str, claim_pass: bool
) -> None:
    chain = build_chain(tmp_path, kind, publish_report=False, project_run=False)
    forged = fabricate_report(chain, claim_pass=claim_pass)
    add_raw_artifact(chain, "artifact.forged", encode(forged), category="validation")
    assert project(chain.env).status == "PROJECTED"
    assert_inconsistent(chain, "recomputation")


def test_the_journal_trusts_a_fabricated_report_so_only_the_coordinator_recomputes(
    tmp_path: Path,
) -> None:
    """Pins the stated trust boundary that makes the recomputation above necessary."""
    chain = build_chain(tmp_path, "badbytes", publish_report=False, project_run=False)
    forged = encode(fabricate_report(chain, claim_pass=True))
    added = add_raw_artifact(chain, "artifact.forged", forged, category="validation")
    assert project(chain.env).status == "PROJECTED"
    head = chain.head()
    run = head_bundle(chain.env)
    receipt = stored_invocation(chain.env).receipt
    assert receipt is not None
    stamp = max(head.task.updated_at, run.bundle.run.updated_at)
    data = head.task.model_dump(mode="python")
    data.update(state="COMPLETED", updated_at=stamp, finished_at=stamp)
    claim = TaskWriteRequest(
        write_id="task.forged",
        task=TaskRecord.model_validate(data),
        current_run=head.current_run,
        evaluation_plan_sha256=head.evaluation_plan_sha256,
        closure=TaskClosureEvidence.model_validate(
            {
                "run_storage_revision": run.storage_revision,
                "run_state": "COMPLETED",
                "attempt_id": "attempt.publish",
                "invocation_fingerprint": receipt.fingerprint,
                "evaluation": {
                    "report_ref": added.reference,
                    "report_sha256": hashlib.sha256(forged).hexdigest(),
                    "plan_sha256": chain.env.evaluation_plan.plan_sha256,
                    "outcome": "PASSED",
                },
            }
        ),
        reason="Forged closure.",
        expected_revision=head.storage_revision,
    )
    assert chain.tasks.write_task(claim).stored.task.state == "COMPLETED"


def test_a_published_report_that_drifted_from_the_run_bytes_is_inconsistent_evidence(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed", publish_report=False, project_run=False)
    drifted = make_report(chain.env).model_copy(
        update={"results": fabricate_report(chain, claim_pass=False).results}
    )
    assert drifted.outcome == "FAILED"
    add_raw_artifact(chain, "artifact.drifted", encode(drifted), category="validation")
    assert project(chain.env).status == "PROJECTED"
    assert_inconsistent(chain, "recomputation")


def test_missing_result_bytes_surface_as_a_storage_error_not_a_closure(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    snapshot = store_fingerprint(chain.env)
    with pytest.raises(StorageUnavailable):
        chain.close(content_store=EmptyContent())
    assert store_fingerprint(chain.env) == snapshot


def test_mismatched_task_head_is_storage_corruption(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    with pytest.raises(StorageCorruptionError):
        chain.close(task_store=WrongKeyTasks(chain.tasks))


# ---------------------------------------------------------------------------
# Projection helper
# ---------------------------------------------------------------------------


def test_fixed_point_helper_is_pure_and_matches_the_projection(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed", project_run=False)
    env = chain.env
    invocation = stored_invocation(env)
    assert is_terminal_projection_fixed_point(head_bundle(env).bundle, invocation) is False
    assert project(env).status == "PROJECTED"
    snapshot = store_fingerprint(env)
    terminal = head_bundle(env).bundle
    assert is_terminal_projection_fixed_point(terminal, invocation) is True
    assert store_fingerprint(env) == snapshot
    no_checkpoint = terminal.model_copy(
        update={"run": terminal.run.model_copy(update={"checkpoint_ref": None})}
    )
    assert is_terminal_projection_fixed_point(no_checkpoint, invocation) is False
    with pytest.raises(TypeError):
        is_terminal_projection_fixed_point(None, invocation)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# After closure the earlier steps are no-ops or refused
# ---------------------------------------------------------------------------


def test_after_closure_bridge_replay_publication_and_projection_are_noops_or_refused(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    env = chain.env
    assert env.driver is not None
    assert chain.close().status == "CLOSED"
    snapshot = store_fingerprint(env)
    head = chain.head()

    replay = asyncio.run(env.driver.run(env.plan, AdapterCounter()))
    assert replay.status == "RECEIVED"
    assert replay.projection_committed_at is None

    assert project(env, task_store=chain.tasks).status == "ALREADY_PROJECTED"

    again = publish_result_artifact(env.record, RESULT_BYTES, clock=fixed_clock, **chain.stores())
    assert again.reference == env.reference
    assert again.task_storage_revision == head.storage_revision

    report = publish_evaluation_report(
        chain.evaluation,
        artifact_id="artifact.report",
        created_at=REPORT_AT,
        fixture_test_only=True,
        clock=fixed_clock,
        **chain.stores(),
    )
    assert report.reference == chain.report.reference

    fresh = b"bytes published after closure\n"
    with pytest.raises(ArtifactPublicationIneligible):
        publish_result_artifact(
            make_record(env.scope, artifact_id="artifact.after", content=fresh),
            fresh,
            clock=fixed_clock,
            **chain.stores(),
        )

    assert store_fingerprint(env) == snapshot
    assert chain.head() == head


def test_a_task_store_without_closure_ports_cannot_read_a_closed_task(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    chain.close()
    with pytest.raises(TaskClosurePortsMissing):
        chain.env.task_store.get_task(chain.env.key)


# ---------------------------------------------------------------------------
# Journal ports and in-process races
# ---------------------------------------------------------------------------


def test_closing_through_a_task_store_without_ports_fails_and_writes_nothing(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    snapshot = store_fingerprint(chain.env)
    with pytest.raises(TaskClosurePortsMissing):
        chain.close(task_store=chain.env.task_store)
    assert store_fingerprint(chain.env) == snapshot
    assert chain.head().task.state == "RUNNING"


def test_a_concurrent_task_transition_wins_the_cas_and_the_closer_conflicts(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "passed")
    hook = RecordingTasks(chain.tasks, lambda: transition_task(chain.env, "WAITING_FOR_QUOTA"))

    with pytest.raises(TaskClosureConflict) as raised:
        chain.close(task_store=hook)

    assert raised.value.__cause__ is not None
    assert chain.head().task.state == "WAITING_FOR_QUOTA"
    assert chain.head().closure is None
    assert_ineligible(chain, "does not permit closure")
    transition_task(chain.env, "RUNNING")
    assert chain.close().status == "CLOSED"


def test_a_closed_task_refuses_a_later_transition(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "failed")
    chain.close()
    head = chain.head()
    data = head.task.model_dump(mode="python")
    data.update(state="WAITING_FOR_QUOTA", finished_at=None)
    data["updated_at"] = head.task.updated_at + timedelta(seconds=1)
    with pytest.raises(TaskStoreConflict, match="lifecycle transition"):
        chain.tasks.write_task(
            TaskWriteRequest(
                write_id="task.after",
                task=TaskRecord.model_validate(data),
                current_run=head.current_run,
                evaluation_plan_sha256=head.evaluation_plan_sha256,
                reason="Move a closed Task.",
                expected_revision=head.storage_revision,
            )
        )
    assert chain.head() == head
    assert head.task.state == "FAILED"


def test_a_run_head_that_moves_before_the_write_conflicts_without_closing(
    tmp_path: Path,
) -> None:
    chain = build_chain(tmp_path, "failed")
    hook = RecordingTasks(
        chain.tasks,
        lambda: add_raw_artifact(chain, "artifact.race", b"race bytes", category=None),
    )
    with pytest.raises(TaskClosureConflict):
        chain.close(task_store=hook)
    assert chain.head().task.state == "RUNNING"
    # The moved Run head holds an undeclared artifact: closure stays ineligible.
    assert_ineligible(chain, "not declared")


def test_two_in_process_closers_with_one_base_replay_the_same_write(tmp_path: Path) -> None:
    chain = build_chain(tmp_path, "passed")
    seen: list[TaskClosure] = []
    outer = RecordingTasks(chain.tasks, lambda: seen.append(chain.close()))
    base = chain.head().storage_revision

    result = chain.close(task_store=outer)

    # The inner closer committed first; the outer one holds the same base, builds the identical
    # content-addressed write ID and gets the original receipt back.
    assert seen[0].status == result.status == "CLOSED"
    assert seen[0].task_storage_revision == result.task_storage_revision == base + 1
    assert seen[0].evidence == result.evidence
    assert chain.head().storage_revision == base + 1
    assert chain.close().status == "ALREADY_CLOSED"


# ---------------------------------------------------------------------------
# Child-process crash and concurrency evidence
# ---------------------------------------------------------------------------


def _worker_env() -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def _prepare(tmp_path: Path, kind: str = "passed") -> Chain:
    chain = build_chain(tmp_path, kind)
    inputs = chain.env.root / "inputs"
    inputs.mkdir()
    (inputs / "task-key.json").write_text(chain.env.key.model_dump_json(), encoding="ascii")
    return chain


def _child(chain: Chain, stage: str, kind: str = "close") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WORKER), str(chain.env.root), stage, kind],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        env=_worker_env(),
    )


def _spawn(chain: Chain, stage: str, kind: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, str(WORKER), str(chain.env.root), stage, kind],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_worker_env(),
    )


@pytest.mark.parametrize("stage", ("task_before", "task_after"))
def test_closure_survives_process_exit_around_the_task_commit(
    tmp_path: Path, stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = _prepare(tmp_path)
    base = chain.head().storage_revision

    crashed = _child(chain, stage)
    assert crashed.returncode == (70 if stage == "task_before" else 71), crashed.stderr
    committed = stage == "task_after"
    head = chain.head()
    assert head.storage_revision == base + (1 if committed else 0)
    assert (head.task.state == "COMPLETED") is committed
    assert (head.closure is not None) is committed

    if committed:
        # Recovery after the commit never reaches the evaluator, in this process ...
        forbid_evaluator(monkeypatch)
        in_process = chain.close()
        assert in_process.status == "ALREADY_CLOSED"
        assert in_process.task_storage_revision == base + 1
        monkeypatch.undo()
    # ... and in a fresh one.
    recovered = _child(chain, "plain")
    assert recovered.returncode == 0, recovered.stderr
    status = "ALREADY_CLOSED" if committed else "CLOSED"
    assert recovered.stdout.strip() == f"OK {status} {base + 1} COMPLETED"
    assert chain.head().storage_revision == base + 1
    assert chain.head().task.state == "COMPLETED"
    assert _child(chain, "plain").stdout.strip() == f"OK ALREADY_CLOSED {base + 1} COMPLETED"
    assert open_tasks(chain.env).get_task(chain.env.key) == chain.head()


def test_two_processes_closing_one_base_replay_a_single_write(tmp_path: Path) -> None:
    chain = _prepare(tmp_path)
    base = chain.head().storage_revision
    children = [_spawn(chain, "sync", "close") for _ in range(2)]
    outputs = [child.communicate(timeout=90) for child in children]
    assert [child.returncode for child in children] == [0, 0], outputs
    assert [out[0].strip() for out in outputs] == [f"OK CLOSED {base + 1} COMPLETED"] * 2, outputs
    assert chain.head().storage_revision == base + 1
    assert chain.close().status == "ALREADY_CLOSED"


def _race(chain: Chain, kinds: tuple[str, str]) -> dict[str, tuple[int, str]]:
    """Start both kinds at a barrier; the first one writes at once, the second a second later."""
    stages = ("sync_first", "sync_second")
    children = [_spawn(chain, stage, kind) for kind, stage in zip(kinds, stages, strict=True)]
    outputs = [child.communicate(timeout=90) for child in children]
    return {
        kind: (child.returncode, out[0].strip())
        for kind, child, out in zip(kinds, children, outputs, strict=True)
    }


def test_closer_winning_the_cas_makes_a_concurrent_transition_lose(tmp_path: Path) -> None:
    chain = _prepare(tmp_path)
    base = chain.head().storage_revision

    results = _race(chain, ("close", "wait"))

    assert results["close"] == (0, f"OK CLOSED {base + 1} COMPLETED"), results
    assert results["wait"] == (3, "CONFLICT"), results
    assert chain.head().storage_revision == base + 1
    assert chain.head().task.state == "COMPLETED"
    assert chain.close().status == "ALREADY_CLOSED"


def test_transition_winning_the_cas_makes_the_closer_lose_then_converge(tmp_path: Path) -> None:
    chain = _prepare(tmp_path)
    base = chain.head().storage_revision

    results = _race(chain, ("wait", "close"))

    assert results["wait"] == (0, f"OK TRANSITIONED {base + 1}"), results
    assert results["close"] == (3, "CONFLICT"), results
    assert chain.head().task.state == "WAITING_FOR_QUOTA"
    assert chain.head().closure is None
    snapshot = store_fingerprint(chain.env)
    blocked = _child(chain, "plain")
    assert blocked.returncode == 4 and blocked.stdout.strip() == "INELIGIBLE", blocked.stderr
    assert store_fingerprint(chain.env) == snapshot

    resumed = _child(chain, "plain", "resume")
    assert resumed.returncode == 0, resumed.stderr
    closed = _child(chain, "plain")
    assert closed.returncode == 0 and closed.stdout.strip() == f"OK CLOSED {base + 3} COMPLETED"
    assert chain.head().task.state == "COMPLETED"


def test_cancelled_chain_closes_in_a_child_process(tmp_path: Path) -> None:
    chain = _prepare(tmp_path, "cancelled")
    base = chain.head().storage_revision
    closed = _child(chain, "plain")
    assert closed.returncode == 0, closed.stderr
    assert closed.stdout.strip() == f"OK CLOSED {base + 1} CANCELLED"
