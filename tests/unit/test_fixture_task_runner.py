from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import aiosqlite
import httpx
import pytest
import requests
from fixture_task_specs import (
    CONTENTS,
    RAW_CONNECT,
    STATE_FILES,
    ForbiddenAdapter,
    LedgerAdapter,
    allow_action,
    business_fingerprint,
    deny_action,
    invocation,
    make_spec,
    new_state,
    open_stores,
    phase_on_disk,
    row_counts,
    run_head,
    run_spec,
    summarize,
    task_head,
    thread_ids,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langsmith.run_helpers import tracing_context
from langsmith.utils import tracing_is_enabled
from pydantic import ValidationError
from test_run_terminal_projection import (
    T_ACTION_END,
    T_ACTION_START,
    T_FINISH,
    T_OBSERVED,
    T_START,
    make_config,
)

import agent_harness.core.fixture_task as fixture_task_module
from agent_harness.contracts import (
    ActionRecord,
    ProviderEventBatch,
    ProviderExecutionResult,
)
from agent_harness.core import (
    EvaluationValidationError,
    FixtureTaskConflict,
    FixtureTaskObservation,
    FixtureTaskOutput,
    FixtureTaskSpec,
    RunProjectionInconsistentEvidence,
    is_settled_known_outcome,
)
from agent_harness.core.fixture_task import _TASK_GRAPH_FORMAT
from agent_harness.core.offline_run import _root_lock
from agent_harness.providers import FakeProviderAdapter, ProviderAdapterResult
from agent_harness.state import (
    SQLiteConfigurationStore,
    StorageCorruptionError,
    StorageUnavailable,
    UnsupportedStorageFormat,
)

WORKER = Path(__file__).resolve().parent.parent / "fixture_task_crash_worker.py"
TASK_GRAPH_HEADER = 1096111178


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


def test_completed_path_closes_and_reads_back_through_a_reopened_store(tmp_path: Path) -> None:
    spec = make_spec(outputs=2)
    state = new_state(tmp_path)
    adapter = LedgerAdapter()

    observation = run_spec(spec, state, adapter)

    assert observation.status == "CLOSED"
    assert observation.task_state == "COMPLETED"
    assert observation.spec_digest == spec.digest
    assert adapter.calls == 1
    summary = summarize(state, spec)
    head = task_head(state, spec)
    assert observation.task_storage_revision == head.storage_revision == summary["task_revision"]
    assert observation.run_storage_revision == run_head(state, spec).storage_revision
    assert summary["result_refs"] == ["artifact.result1", "artifact.result2"]
    assert summary["validation_refs"] == ["artifact.report"]
    assert summary["run_artifacts"] == ["artifact.result1", "artifact.result2", "artifact.report"]
    assert (summary["run_state"], summary["step_state"], summary["attempt_outcome"]) == (
        "COMPLETED",
        "COMPLETED",
        "SUCCEEDED",
    )
    assert summary["closure"]["evaluation"]["outcome"] == "PASSED"
    assert summary["closure"]["evaluation"]["plan_sha256"] == spec.evaluation_plan.plan_sha256
    # Every stored fact comes back through full journal validation of a reopened store.
    reopened = open_stores(state)["tasks"]
    assert reopened.get_task(spec.key) == head
    assert reopened.get_task_revision(spec.key, 1) is not None
    assert head.closure is not None and head.task.finished_at is not None


def test_mismatching_bytes_close_the_task_failed_through_evaluation(tmp_path: Path) -> None:
    spec = make_spec(expected=(b"bytes the Task never produced\n",))
    state = new_state(tmp_path)

    observation = run_spec(spec, state, LedgerAdapter())

    assert (observation.status, observation.task_state) == ("CLOSED", "FAILED")
    summary = summarize(state, spec)
    assert summary["run_state"] == "COMPLETED"
    assert summary["closure"]["evaluation"]["outcome"] == "FAILED"
    assert summary["validation_refs"] == ["artifact.report"]


@pytest.mark.parametrize(
    ("scenario", "deny", "state"),
    [("SUCCESS", True, "FAILED"), ("CANCELLATION", False, "CANCELLED")],
)
def test_settled_failed_and_cancelled_runs_close_without_publication(
    tmp_path: Path, scenario: Any, deny: bool, state: str
) -> None:
    spec = make_spec()
    directory = new_state(tmp_path)
    adapter = LedgerAdapter(scenario)

    observation = run_spec(
        spec, directory, adapter, authorizer=deny_action if deny else allow_action
    )

    assert (observation.status, observation.task_state) == ("CLOSED", state)
    summary = summarize(directory, spec)
    assert summary["result_refs"] == [] and summary["validation_refs"] == []
    assert summary["run_artifacts"] == []
    assert summary["closure"]["evaluation"] is None
    assert summary["closure"]["run_state"] == state
    assert adapter.calls == 1


def test_unknown_outcome_waits_before_any_publication_and_never_dispatches_twice(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    adapter = LedgerAdapter("UNKNOWN_OUTCOME")

    first = run_spec(spec, state, adapter)
    second = run_spec(spec, state, adapter)

    assert first.status == second.status == "WAITING_RECONCILIATION"
    assert first.task_state is None
    assert adapter.calls == 1
    summary = summarize(state, spec)
    assert summary["task_state"] == "RUNNING"
    assert summary["result_refs"] == [] and summary["validation_refs"] == []
    assert summary["run_artifacts"] == [] and summary["run_state"] == "PENDING"
    assert summary["invocation_phase"] == "RECEIVED"
    assert task_head(state, spec).closure is None


class StubAdapter:
    """Test double that retains a hand-built result for the one Attempt."""

    def __init__(
        self,
        spec: FixtureTaskSpec,
        result_changes: dict[str, Any],
        actions: tuple[ActionRecord, ...] = (),
    ) -> None:
        self.spec = spec
        self.result_changes = result_changes
        self.actions = actions
        self.calls = 0
        self.inner = FakeProviderAdapter(fixture_test_only=True)

    @property
    def capabilities(self) -> Any:
        return self.inner.capabilities

    async def execute(self, request: Any, *args: Any, **kwargs: Any) -> ProviderAdapterResult:
        self.calls += 1
        values: dict[str, Any] = {
            "request_id": request.request_id,
            "scope": request.scope,
            "attempt_id": request.attempt_id,
            "outcome": "SUCCEEDED",
            "started_at": T_START,
            "finished_at": T_FINISH,
            "observed_at": T_OBSERVED,
            "process_terminated": True,
            "effects": "NONE",
        }
        values.update(self.result_changes)
        result = ProviderExecutionResult.model_validate(values)
        return ProviderAdapterResult(
            exchange=ProviderEventBatch(request=request, result=result), actions=self.actions
        )


@pytest.mark.parametrize("shape", ["process-not-terminated", "action-still-dispatched"])
def test_unsettled_known_outcome_waits_before_any_publication(tmp_path: Path, shape: str) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    if shape == "process-not-terminated":
        adapter = StubAdapter(spec, {"process_terminated": False})
    else:
        dispatched = ActionRecord.model_validate(
            {
                "intent": spec.invocation_plan.actions[0],
                "outcome": "DISPATCHED",
                "created_at": T_ACTION_START,
                "updated_at": T_ACTION_START,
                "dispatched_at": T_ACTION_START,
            }
        )
        adapter = StubAdapter(spec, {"effects": "COMPLETE"}, (dispatched,))

    observation = run_spec(spec, state, adapter)

    assert observation.status == "WAITING_RECONCILIATION" and observation.task_state is None
    summary = summarize(state, spec)
    assert summary["task_state"] == "RUNNING"
    assert summary["result_refs"] == [] and summary["validation_refs"] == []
    assert summary["run_artifacts"] == [] and summary["run_state"] == "PENDING"
    record = invocation(state, spec)
    assert record is not None and record.receipt is not None
    assert is_settled_known_outcome(record) is False
    assert run_spec(spec, state, adapter).status == "WAITING_RECONCILIATION"
    assert adapter.calls == 1


def test_receipt_that_contradicts_its_actions_stops_with_a_typed_error(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    action = ActionRecord.model_validate(
        {
            "intent": spec.invocation_plan.actions[0],
            "outcome": "SUCCEEDED",
            "created_at": T_ACTION_START,
            "updated_at": T_ACTION_END,
            "dispatched_at": T_ACTION_START,
            "finished_at": T_ACTION_END,
        }
    )
    adapter = StubAdapter(spec, {"effects": "NONE"}, (action,))

    with pytest.raises(RunProjectionInconsistentEvidence):
        run_spec(spec, state, adapter)

    summary = summarize(state, spec)
    assert summary["task_state"] == "RUNNING"
    assert summary["result_refs"] == [] and summary["validation_refs"] == []
    record = invocation(state, spec)
    assert record is not None
    with pytest.raises(RunProjectionInconsistentEvidence):
        is_settled_known_outcome(record)


def test_settled_predicate_matches_the_projection_rules(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    assert run_spec(spec, state, LedgerAdapter()).status == "CLOSED"
    record = invocation(state, spec)
    assert record is not None
    assert is_settled_known_outcome(record) is True
    with pytest.raises(TypeError):
        is_settled_known_outcome(object())  # type: ignore[arg-type]
    unsettled = record.model_copy(update={"receipt": None, "phase": "DISPATCHED"})
    assert is_settled_known_outcome(unsettled) is False


def test_cancellation_before_dispatch_leaves_the_task_running_and_later_resumes(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    adapter = LedgerAdapter()
    cancelled = asyncio.Event()
    cancelled.set()

    first = run_spec(spec, state, adapter, cancellation=cancelled)

    assert first.status == "CANCELLED_BEFORE_DISPATCH" and first.task_state is None
    assert adapter.calls == 0
    assert summarize(state, spec)["task_state"] == "RUNNING"
    record = invocation(state, spec)
    assert record is not None and record.phase == "PLANNED"

    second = run_spec(spec, state, adapter)

    assert (second.status, second.task_state) == ("CLOSED", "COMPLETED")
    assert adapter.calls == 1


def test_closed_spec_reinvocation_is_a_business_store_no_op(tmp_path: Path) -> None:
    spec = make_spec(outputs=2)
    state = new_state(tmp_path)
    first = run_spec(spec, state, LedgerAdapter())
    before = business_fingerprint(state)

    second = run_spec(spec, state, ForbiddenAdapter())

    assert second == first
    after = business_fingerprint(state)
    for name, value in before.items():
        if name != "task_graph.sqlite":
            assert after[name] == value, name
    # Task-graph checkpoints may append, and only the owned task graph database does.
    assert (
        after["task_graph.sqlite"][1]["checkpoints"]
        >= before["task_graph.sqlite"][1]["checkpoints"]
    )


# ---------------------------------------------------------------------------
# The outer LangGraph graph
# ---------------------------------------------------------------------------


def test_task_graph_is_a_real_langgraph_with_a_real_sqlite_checkpointer(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    run_spec(spec, state, LedgerAdapter())

    graph_path = state / "task_graph.sqlite"
    connection = RAW_CONNECT(f"file:{graph_path}?mode=ro", uri=True)
    try:
        assert connection.execute("PRAGMA application_id").fetchone()[0] == TASK_GRAPH_HEADER
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] >= 10
    finally:
        connection.close()
    assert thread_ids(graph_path) == {f"fixture-task-v1-{spec.digest}"}
    # The bridge keeps its own graph file and thread; the outer thread never lands there.
    bridge_threads = thread_ids(state / "graph.sqlite")
    assert len(bridge_threads) == 1
    assert all(item.startswith("offline-run-v1-") for item in bridge_threads)

    async def latest() -> dict[str, Any]:
        async with AsyncSqliteSaver.from_conn_string(str(graph_path)) as saver:
            snapshot = await saver.aget_tuple(
                {"configurable": {"thread_id": f"fixture-task-v1-{spec.digest}"}}
            )
        assert snapshot is not None
        return dict(snapshot.checkpoint["channel_values"])

    values = asyncio.run(latest())
    assert values["stop"] == "CLOSED" and values["step"] == "close"
    assert values["spec_digest"] == spec.digest


def test_resume_continues_from_the_pending_outer_node_without_replaying_earlier_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    adapter = LedgerAdapter()
    calls: dict[str, int] = {"configure": 0, "execute": 0, "publish": 0}
    original_configure = fixture_task_module._configure
    original_execute = fixture_task_module._execute
    original_publish = fixture_task_module._publish_results

    def configure(context: Any) -> None:
        calls["configure"] += 1
        original_configure(context)

    async def execute(context: Any) -> Any:
        calls["execute"] += 1
        return await original_execute(context)

    def publish(context: Any) -> None:
        calls["publish"] += 1
        if calls["publish"] == 1:
            raise RuntimeError("simulated failure after the node began")
        original_publish(context)

    monkeypatch.setattr(fixture_task_module, "_configure", configure)
    monkeypatch.setattr(fixture_task_module, "_execute", execute)
    monkeypatch.setattr(fixture_task_module, "_publish_results", publish)

    with pytest.raises(RuntimeError, match="simulated failure"):
        run_spec(spec, state, adapter)
    assert summarize(state, spec)["task_state"] == "RUNNING"

    observation = run_spec(spec, state, adapter)

    assert observation.status == "CLOSED"
    assert calls == {"configure": 1, "execute": 1, "publish": 2}
    assert adapter.calls == 1


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------


def _worker_env() -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
    }


def prepare_root(
    tmp_path: Path,
    name: str,
    spec: FixtureTaskSpec,
    scenario: str = "SUCCESS",
    deny: bool = False,
) -> Path:
    root = tmp_path / name
    (root / "state").mkdir(parents=True)
    (root / "spec.json").write_text(spec.model_dump_json(), encoding="ascii")
    (root / "scenario.json").write_text(
        json.dumps({"scenario": scenario, "deny": deny}), encoding="ascii"
    )
    return root


def child(root: Path, *arguments: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(WORKER), str(root), *(str(item) for item in arguments)],
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
        env=_worker_env(),
    )


def observation_of(process: subprocess.CompletedProcess[str]) -> FixtureTaskObservation:
    assert process.returncode == 0, process.stderr or process.stdout
    line = next(item for item in process.stdout.splitlines() if item.startswith("{"))
    return FixtureTaskObservation.model_validate_json(line)


def ledger_starts(root: Path) -> int:
    path = root / "ledger.sqlite"
    if not path.exists():
        return 0
    connection = RAW_CONNECT(path)
    try:
        return int(
            connection.execute("SELECT COUNT(*) FROM calls WHERE phase='start'").fetchone()[0]
        )
    finally:
        connection.close()


def assert_waiting(root: Path, spec: FixtureTaskSpec) -> None:
    summary = summarize(root / "state", spec)
    assert summary["task_state"] == "RUNNING"
    assert summary["result_refs"] == [] and summary["validation_refs"] == []
    assert summary["run_state"] == "PENDING" and summary["run_artifacts"] == []


# ---------------------------------------------------------------------------
# The real bridge inside the execute node, through its resume paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "stage",
    [
        "bridge_pending_write_after",
        "bridge_receipt_checkpoint_before",
        "bridge_receipt_checkpoint_after",
        "projection_before",
        "projection_after",
    ],
)
def test_real_bridge_resumes_inside_the_execute_node(tmp_path: Path, stage: str) -> None:
    spec = make_spec()
    reference = prepare_root(tmp_path, "reference", spec)
    reference_run = child(reference, "plain")
    assert observation_of(reference_run).status == "CLOSED"
    root = prepare_root(tmp_path, "crashed", spec)

    crashed = child(root, stage)
    assert crashed.returncode in (70, 71, 72), crashed.stderr
    assert phase_on_disk(root / "state") == "RECEIVED"
    assert ledger_starts(root) == 1

    resumed = observation_of(child(root, "plain"))

    assert (resumed.status, resumed.task_state) == ("CLOSED", "COMPLETED")
    assert ledger_starts(root) == 1
    assert summarize(root / "state", spec) == summarize(reference / "state", spec)
    # Bridge checkpoints carry the bridge thread with an empty namespace; the outer thread does
    # not land in the bridge graph database and vice versa.
    bridge_threads = thread_ids(root / "state" / "graph.sqlite")
    assert len(bridge_threads) == 1
    assert all(item.startswith("offline-run-v1-") for item in bridge_threads)
    assert thread_ids(root / "state" / "task_graph.sqlite") == {f"fixture-task-v1-{spec.digest}"}


# ---------------------------------------------------------------------------
# The dispatch window and the full commit boundary matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "calls_at_crash"),
    [
        ("dispatch_after", 0),
        ("adapter_before", 1),
        ("adapter_after", 1),
        ("response_before", 1),
    ],
)
def test_the_window_between_dispatch_marker_and_response_waits_permanently(
    tmp_path: Path, stage: str, calls_at_crash: int
) -> None:
    spec = make_spec()
    root = prepare_root(tmp_path, "window", spec)

    crashed = child(root, stage)
    assert crashed.returncode in (70, 71), crashed.stderr
    assert phase_on_disk(root / "state") == "DISPATCHED"
    assert ledger_starts(root) == calls_at_crash

    for _ in range(2):
        resumed = observation_of(child(root, "plain"))
        assert resumed.status == "WAITING_RECONCILIATION" and resumed.task_state is None
        assert ledger_starts(root) == calls_at_crash
        assert_waiting(root, spec)
        assert phase_on_disk(root / "state") == "DISPATCHED"


@pytest.mark.parametrize("stage", ["dispatch_before", "response_after"])
def test_the_dispatch_window_edges_converge(tmp_path: Path, stage: str) -> None:
    spec = make_spec()
    reference = prepare_root(tmp_path, "reference", spec)
    assert observation_of(child(reference, "plain")).status == "CLOSED"
    root = prepare_root(tmp_path, "edge", spec)

    crashed = child(root, stage)
    assert crashed.returncode in (70, 71), crashed.stderr
    expected_phase, calls = ("PLANNED", 0) if stage == "dispatch_before" else ("RECEIVED", 1)
    assert phase_on_disk(root / "state") == expected_phase
    assert ledger_starts(root) == calls

    assert observation_of(child(root, "plain")).status == "CLOSED"
    assert ledger_starts(root) == 1
    assert summarize(root / "state", spec) == summarize(reference / "state", spec)


def _matrix(
    tmp_path: Path,
    spec: FixtureTaskSpec,
    *,
    scenario: str,
    deny: bool,
    expected_state: str,
    expected_run_state: str,
    expected_evaluation: str | None,
) -> None:
    reference = prepare_root(tmp_path, "reference", spec, scenario, deny)
    counted = child(reference, "count")
    final = observation_of(counted)
    assert (final.status, final.task_state) == ("CLOSED", expected_state)
    expected_summary = summarize(reference / "state", spec)
    assert expected_summary["run_state"] == expected_run_state
    evaluation = expected_summary["closure"]["evaluation"]
    assert (None if evaluation is None else evaluation["outcome"]) == expected_evaluation
    commits = int(
        next(line for line in counted.stdout.splitlines() if line.startswith("COMMITS ")).split()[1]
    )
    assert commits > 20
    logged = json.loads((reference / "commits.json").read_text(encoding="ascii"))
    assert len(logged) == commits
    # The matrix crosses a commit of every owned database, not only the business stores.
    assert set(logged) == set(STATE_FILES)
    assert ledger_starts(reference) == 1

    points = [(mode, index) for index in range(1, commits + 1) for mode in ("before", "after")]

    phases: set[str | None] = set()

    def run_point(point: tuple[str, int]) -> str | None:
        mode, index = point
        label = f"crash_{mode}@{index}"
        root = prepare_root(tmp_path, f"point-{mode}-{index}", spec, scenario, deny)
        crashed = child(root, f"crash_{mode}", index)
        if crashed.returncode != (70 if mode == "before" else 71):
            return f"{label}: did not stop at the boundary (rc {crashed.returncode})"
        phase = phase_on_disk(root / "state")
        phases.add(phase)
        calls_at_crash = ledger_starts(root)
        resumed = child(root, "plain")
        if resumed.returncode != 0:
            return f"{label}: re-invocation failed: {resumed.stderr or resumed.stdout}"
        result = observation_of(resumed)
        calls_after = ledger_starts(root)
        state = root / "state"
        if phase == "DISPATCHED":
            # After the dispatch marker and before the response commit: reconciliation stays
            # pending permanently, with no second adapter call.
            if result.status != "WAITING_RECONCILIATION" or calls_after != calls_at_crash:
                return f"{label}: expected permanent waiting, got {result.status} ({calls_after})"
            summary = summarize(state, spec)
            if summary["task_state"] != "RUNNING" or summary["result_refs"]:
                return f"{label}: waiting state is not the attached RUNNING Task"
            return None
        if result.status != "CLOSED" or result.task_state != expected_state:
            return f"{label}: did not converge ({result.status}, {result.task_state})"
        if phase == "RECEIVED" and calls_after != calls_at_crash:
            return f"{label}: a second adapter call was made"
        if calls_after != 1:
            return f"{label}: adapter call ledger is {calls_after}"
        summary = summarize(state, spec)
        if summary != expected_summary:
            return f"{label}: resumed state differs from the uninterrupted run"
        return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        failures = [item for item in pool.map(run_point, points) if item is not None]
    assert not failures, "\n".join(failures)
    # Boundaries fell before the journal existed, and on each side of the dispatch marker and
    # of the response commit.
    assert phases == {None, "PLANNED", "DISPATCHED", "RECEIVED"}


def test_crash_matrix_over_every_durable_commit_of_the_completed_path(tmp_path: Path) -> None:
    _matrix(
        tmp_path,
        make_spec(outputs=2),
        scenario="SUCCESS",
        deny=False,
        expected_state="COMPLETED",
        expected_run_state="COMPLETED",
        expected_evaluation="PASSED",
    )


def test_crash_matrix_over_every_durable_commit_of_the_failed_run_path(tmp_path: Path) -> None:
    _matrix(
        tmp_path,
        make_spec(),
        scenario="SUCCESS",
        deny=True,
        expected_state="FAILED",
        expected_run_state="FAILED",
        expected_evaluation=None,
    )


def test_crash_matrix_over_every_durable_commit_of_the_cancelled_path(tmp_path: Path) -> None:
    _matrix(
        tmp_path,
        make_spec(),
        scenario="CANCELLATION",
        deny=False,
        expected_state="CANCELLED",
        expected_run_state="CANCELLED",
        expected_evaluation=None,
    )


def test_crash_matrix_over_every_durable_commit_of_the_evaluation_failed_path(
    tmp_path: Path,
) -> None:
    _matrix(
        tmp_path,
        make_spec(expected=(b"unexpected fixture bytes\n",)),
        scenario="SUCCESS",
        deny=False,
        expected_state="FAILED",
        expected_run_state="COMPLETED",
        expected_evaluation="FAILED",
    )


def test_two_runner_processes_on_one_directory_stop_safely_and_converge(tmp_path: Path) -> None:
    spec = make_spec()
    root = prepare_root(tmp_path, "pair", spec)
    owner = subprocess.Popen(
        [sys.executable, str(WORKER), str(root), "hold"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_worker_env(),
    )
    try:
        deadline = time.monotonic() + 60
        while not (root / "owner-ready").exists():
            assert owner.poll() is None, owner.communicate()
            assert time.monotonic() < deadline, "owner never reached the adapter"
            time.sleep(0.02)
        rival = observation_of(child(root, "plain"))
        assert rival.status == "BUSY"
        assert rival.task_state is None and rival.task_storage_revision is None
        assert ledger_starts(root) == 1
        (root / "owner-release").write_text("go", encoding="ascii")
        stdout, stderr = owner.communicate(timeout=60)
        assert owner.returncode == 0, stderr
        first = FixtureTaskObservation.model_validate_json(stdout.splitlines()[0])
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.communicate()

    assert (first.status, first.task_state) == ("CLOSED", "COMPLETED")
    third = observation_of(child(root, "plain"))
    assert third == first
    assert ledger_starts(root) == 1
    assert thread_ids(root / "state" / "task_graph.sqlite") == {f"fixture-task-v1-{spec.digest}"}


# ---------------------------------------------------------------------------
# Ownership, errors and tracing
# ---------------------------------------------------------------------------


def test_runner_lock_contention_returns_busy_before_any_state_exists(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)

    with _root_lock(state, fixture_task_module._RUNNER_LOCK_NAME):
        observation = run_spec(spec, state, ForbiddenAdapter())

    assert observation.status == "BUSY" and observation.spec_digest == spec.digest
    assert sorted(path.name for path in state.iterdir()) == [fixture_task_module._RUNNER_LOCK_NAME]
    adapter = LedgerAdapter()
    assert run_spec(spec, state, adapter).status == "CLOSED"
    assert adapter.calls == 1


def test_bridge_lock_busy_in_the_driver_constructor_returns_busy(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)

    with _root_lock(state):
        observation = run_spec(spec, state, ForbiddenAdapter())

    assert observation.status == "BUSY"
    assert not (state / "task_graph.sqlite").exists()
    adapter = LedgerAdapter()
    assert run_spec(spec, state, adapter).status == "CLOSED"
    assert adapter.calls == 1


def test_bridge_lock_busy_inside_run_returns_busy_and_a_later_run_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    holders: list[Any] = []
    original_attach = fixture_task_module._attach

    def attach_then_take_the_bridge_lock(context: Any) -> None:
        original_attach(context)
        holder = _root_lock(context.driver.state_directory)
        holder.__enter__()
        holders.append(holder)

    monkeypatch.setattr(fixture_task_module, "_attach", attach_then_take_the_bridge_lock)
    adapter = LedgerAdapter()
    try:
        observation = run_spec(spec, state, adapter)
    finally:
        for holder in holders:
            holder.__exit__(None, None, None)
    monkeypatch.setattr(fixture_task_module, "_attach", original_attach)

    assert observation.status == "BUSY" and observation.task_storage_revision is None
    assert adapter.calls == 0
    assert task_head(state, spec).task.state == "RUNNING"
    assert invocation(state, spec) is None
    resumed = run_spec(spec, state, adapter)
    assert (resumed.status, resumed.task_state) == ("CLOSED", "COMPLETED")
    assert adapter.calls == 1


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("database is locked: {state}", StorageUnavailable),
        ("database or disk is full", StorageUnavailable),
        ("disk I/O error: {state}", StorageUnavailable),
        ("unable to open database file: {state}", StorageUnavailable),
        ("file is not a database: {state}", UnsupportedStorageFormat),
        ("no such table: writes in {state}", StorageCorruptionError),
    ],
)
def test_saver_operational_errors_map_to_sanitized_storage_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str, expected: type[Exception]
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    failures: list[int] = []
    original = AsyncSqliteSaver.aput_writes

    async def failing(self: AsyncSqliteSaver, *args: Any, **kwargs: Any) -> None:
        if not isinstance(self, fixture_task_module._TaskGraphSaver):
            await original(self, *args, **kwargs)
            return
        failures.append(1)
        raise sqlite3.OperationalError(message.format(state=state))

    monkeypatch.setattr(AsyncSqliteSaver, "aput_writes", failing)
    adapter = LedgerAdapter()
    with pytest.raises(expected) as info:
        run_spec(spec, state, adapter)

    assert failures
    assert isinstance(info.value.__cause__, sqlite3.OperationalError)
    assert str(state) not in str(info.value)
    monkeypatch.setattr(AsyncSqliteSaver, "aput_writes", original)

    assert run_spec(spec, state, adapter).status == "CLOSED"
    assert adapter.calls == 1


@pytest.mark.parametrize("boundary", ["connection", "setup", "read", "write"])
def test_task_graph_saver_boundaries_map_sqlite_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    error = sqlite3.OperationalError(f"database is locked: {state}")
    if boundary == "connection":
        original_connect = aiosqlite.connect

        def fail_connection(database: Any, *args: Any, **kwargs: Any) -> Any:
            if str(database).endswith("task_graph.sqlite"):
                raise error
            return original_connect(database, *args, **kwargs)

        monkeypatch.setattr(aiosqlite, "connect", fail_connection)
    elif boundary == "setup":
        original_setup = AsyncSqliteSaver.setup

        async def fail_setup(self: AsyncSqliteSaver) -> None:
            if not isinstance(self, fixture_task_module._TaskGraphSaver):
                await original_setup(self)
                return
            del self
            raise error

        monkeypatch.setattr(AsyncSqliteSaver, "setup", fail_setup)
    elif boundary == "read":
        original_read = AsyncSqliteSaver.aget_tuple

        async def fail_read(self: AsyncSqliteSaver, *args: Any, **kwargs: Any) -> Any:
            if not isinstance(self, fixture_task_module._TaskGraphSaver):
                return await original_read(self, *args, **kwargs)
            del self, args, kwargs
            raise error

        monkeypatch.setattr(AsyncSqliteSaver, "aget_tuple", fail_read)
    else:
        original_write = AsyncSqliteSaver.aput_writes

        async def fail_write(self: AsyncSqliteSaver, *args: Any, **kwargs: Any) -> None:
            if not isinstance(self, fixture_task_module._TaskGraphSaver):
                await original_write(self, *args, **kwargs)
                return
            del self, args, kwargs
            raise error

        monkeypatch.setattr(AsyncSqliteSaver, "aput_writes", fail_write)

    with pytest.raises(StorageUnavailable) as info:
        run_spec(spec, state, LedgerAdapter())
    assert info.value.__cause__ is error
    assert str(state) not in str(info.value)


def test_task_graph_format_initialization_maps_sqlite_error_with_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    error = sqlite3.OperationalError(f"disk I/O error: {state}")

    def fail_initialization(path: Path, fmt: Any) -> None:
        del path, fmt
        raise error

    monkeypatch.setattr(fixture_task_module, "_initialize_graph_format", fail_initialization)
    with pytest.raises(StorageUnavailable) as info:
        run_spec(spec, state, LedgerAdapter())
    assert info.value.__cause__ is error
    assert str(state) not in str(info.value)


def test_actual_corrupt_task_graph_format_is_sanitized_and_preserves_sqlite_cause(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    corrupt = state / "task_graph.sqlite"
    corrupt.write_bytes(b"not a sqlite database")

    with pytest.raises(UnsupportedStorageFormat) as info:
        run_spec(spec, state, LedgerAdapter())
    assert isinstance(info.value.__cause__, sqlite3.Error)
    assert str(state) not in str(info.value)


def test_task_graph_preflight_lock_is_unavailable_and_recovers(tmp_path: Path) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    graph_path = state / "task_graph.sqlite"
    getattr(fixture_task_module, "_initialize_graph_format")(graph_path, _TASK_GRAPH_FORMAT)
    lock = sqlite3.connect(graph_path, timeout=0.1, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    try:
        with pytest.raises(StorageUnavailable) as info:
            run_spec(spec, state, LedgerAdapter())
        assert isinstance(info.value.__cause__, sqlite3.OperationalError)
        assert "locked" in str(info.value.__cause__).lower()
        assert str(state) not in str(info.value)
    finally:
        lock.rollback()
        lock.close()

    adapter = LedgerAdapter()
    observation = run_spec(spec, state, adapter)
    assert (observation.status, observation.task_state) == ("CLOSED", "COMPLETED")
    assert adapter.calls == 1


@pytest.mark.parametrize("source", ["node", "provider"])
def test_node_and_provider_sqlite_errors_keep_their_original_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    error = sqlite3.OperationalError(f"provider database is locked: {state}")

    if source == "node":

        def fail_configure(context: Any) -> None:
            del context
            raise error

        monkeypatch.setattr(fixture_task_module, "_configure", fail_configure)
        adapter: Any = LedgerAdapter()
    else:

        class FailingAdapter(LedgerAdapter):
            async def execute(self, *args: Any, **kwargs: Any) -> Any:
                del args, kwargs
                raise error

        adapter = FailingAdapter()

    with pytest.raises(sqlite3.OperationalError) as info:
        run_spec(spec, state, adapter)
    assert info.value is error
    assert str(state) in str(info.value)


def test_missing_project_predecessor_is_rejected_before_business_writes(tmp_path: Path) -> None:
    base = make_spec()
    project = base.project.model_copy(update={"config_revision": 2})
    snapshot = base.snapshot.model_copy(update={"project": project})
    spec = make_spec(config=snapshot)
    state = new_state(tmp_path)

    with pytest.raises(ValueError, match="preceding Project revision"):
        run_spec(spec, state, LedgerAdapter())
    assert all(
        count == 0
        for tables in row_counts(state).values()
        for table, count in tables.items()
        if table != "metadata"
    )


def test_seeded_project_revision_two_closes_and_reenters(tmp_path: Path) -> None:
    base = make_spec()
    project = base.project.model_copy(update={"config_revision": 2})
    snapshot = base.snapshot.model_copy(update={"project": project})
    spec = make_spec(config=snapshot)
    state = new_state(tmp_path)
    configuration = SQLiteConfigurationStore(state / "configuration.sqlite")
    assert configuration.save_project_revision(base.project, None).value == "created"

    adapter = LedgerAdapter()
    first = run_spec(spec, state, adapter)
    before = {
        name: value
        for name, value in business_fingerprint(state).items()
        if name != "task_graph.sqlite"
    }
    second = run_spec(spec, state, adapter)

    assert (first.status, first.task_state) == ("CLOSED", "COMPLETED")
    assert second == first
    after = {
        name: value
        for name, value in business_fingerprint(state).items()
        if name != "task_graph.sqlite"
    }
    assert after == before
    assert adapter.calls == 1


def test_changed_revision_conflict_precedes_missing_predecessor_error(
    tmp_path: Path,
) -> None:
    original = make_spec()
    state = new_state(tmp_path)
    assert run_spec(original, state, LedgerAdapter()).status == "CLOSED"
    before = business_fingerprint(state)

    project = original.project.model_copy(update={"config_revision": 3})
    snapshot = original.snapshot.model_copy(update={"project": project})
    changed = make_spec(config=snapshot)
    with pytest.raises(FixtureTaskConflict):
        run_spec(changed, state, LedgerAdapter())

    assert business_fingerprint(state) == before


def test_tracing_stays_suppressed_with_environment_set_and_an_ambient_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    seen: dict[str, list[bool | str]] = {"outer_nodes": [], "adapter": []}
    blocked: list[str] = []
    original_configure = fixture_task_module._configure
    original_close = fixture_task_module._close

    def configure(context: Any) -> None:
        seen["outer_nodes"].append(tracing_is_enabled())
        original_configure(context)

    def close(context: Any) -> Any:
        seen["outer_nodes"].append(tracing_is_enabled())
        return original_close(context)

    class TracingAdapter(LedgerAdapter):
        async def execute(self, *args: Any, **kwargs: Any) -> Any:
            seen["adapter"].append(tracing_is_enabled())
            return await super().execute(*args, **kwargs)

    def reject(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        blocked.append("http")
        raise AssertionError("tracing attempted an external request")

    monkeypatch.setattr(fixture_task_module, "_configure", configure)
    monkeypatch.setattr(fixture_task_module, "_close", close)
    monkeypatch.setattr(httpx.Client, "send", reject)
    monkeypatch.setattr(httpx.AsyncClient, "send", reject)
    monkeypatch.setattr(requests.Session, "send", reject)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fixture-only-not-a-credential")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:1")

    with tracing_context(enabled=True, parent=False):
        assert tracing_is_enabled() is True
        observation = run_spec(spec, state, TracingAdapter())
        assert tracing_is_enabled() is True

    assert observation.status == "CLOSED"
    assert seen == {"outer_nodes": [False, False], "adapter": [False]}
    assert blocked == []


# ---------------------------------------------------------------------------
# Validation, preflight and file hygiene
# ---------------------------------------------------------------------------


def test_gate_and_spec_validation_precede_any_store_or_file_access(tmp_path: Path) -> None:
    spec = make_spec()
    missing = tmp_path / "missing"
    empty = new_state(tmp_path, "empty")

    for gate in (False, 1, None, "true"):
        with pytest.raises(EvaluationValidationError, match="test-only"):
            asyncio.run(
                fixture_task_module.run_fixture_task(
                    spec,
                    missing,
                    None,
                    fixture_test_only=gate,  # type: ignore[arg-type]
                )
            )
    invalid = spec.model_copy(update={"test_only": False})
    with pytest.raises(ValueError, match="valid FixtureTaskSpec"):
        run_spec(invalid, missing, None)
    with pytest.raises(TypeError, match="FixtureTaskSpec"):
        run_spec(object(), missing, None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="pathlib.Path"):
        run_spec(spec, str(empty), None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="asyncio.Event"):
        run_spec(spec, empty, None, cancellation=object())
    with pytest.raises(ValueError, match="existing directory"):
        run_spec(spec, missing, None)
    future = spec.model_copy(
        update={"report_created_at": spec.report_created_at.replace(year=2999)}
    )
    with pytest.raises(ValueError, match="future"):
        run_spec(future, empty, None)

    assert not missing.exists()
    assert list(empty.iterdir()) == []


def _replace(spec: FixtureTaskSpec, **changes: Any) -> dict[str, Any]:
    return {**spec.model_dump(mode="python"), **changes}


def _mutations() -> dict[str, Callable[[FixtureTaskSpec], dict[str, Any]]]:
    def bad_bytes(spec: FixtureTaskSpec) -> dict[str, Any]:
        output = FixtureTaskOutput(record=spec.outputs[0].record, content=b"other")
        return _replace(spec, outputs=(output,))

    def unpinned_plan(spec: FixtureTaskSpec) -> dict[str, Any]:
        plan = spec.evaluation_plan.model_copy(update={"task_input_sha256": "0" * 64})
        return _replace(spec, evaluation_plan=plan)

    def attach_after_evaluation(spec: FixtureTaskSpec) -> dict[str, Any]:
        return _replace(spec, attached_at=spec.evaluated_at.replace(minute=30))

    def report_before_evaluation(spec: FixtureTaskSpec) -> dict[str, Any]:
        return _replace(spec, report_created_at=spec.evaluated_at.replace(minute=1))

    def running_task(spec: FixtureTaskSpec) -> dict[str, Any]:
        return _replace(spec, task=spec.task.model_copy(update={"state": "RUNNING"}))

    def report_id_clash(spec: FixtureTaskSpec) -> dict[str, Any]:
        return _replace(spec, report_artifact_id=spec.outputs[0].record.artifact_id)

    def checkpointed_run(spec: FixtureTaskSpec) -> dict[str, Any]:
        run = spec.run.run.model_copy(update={"checkpoint_ref": "checkpoint.fixture"})
        bundle = spec.run.model_copy(update={"run": run})
        return _replace(spec, run=bundle)

    def other_scope_plan(spec: FixtureTaskSpec) -> dict[str, Any]:
        scope = spec.scope.model_copy(update={"run_id": "run.other"})
        request = spec.invocation_plan.request.model_copy(update={"scope": scope})
        return _replace(
            spec, invocation_plan=spec.invocation_plan.model_copy(update={"request": request})
        )

    return {
        "test_only_false": lambda spec: _replace(spec, test_only=False),
        "bytes_do_not_match_record": bad_bytes,
        "plan_not_pinned_to_task_inputs": unpinned_plan,
        "attach_after_evaluation": attach_after_evaluation,
        "report_before_evaluation": report_before_evaluation,
        "task_not_pending": running_task,
        "report_id_clashes_with_output": report_id_clash,
        "run_bundle_already_checkpointed": checkpointed_run,
        "plan_for_another_run": other_scope_plan,
    }


@pytest.mark.parametrize("name", sorted(_mutations()))
def test_spec_validation_rejects_inconsistent_inputs(name: str) -> None:
    spec = make_spec()
    with pytest.raises(ValidationError):
        FixtureTaskSpec.model_validate(_mutations()[name](spec))


def test_spec_validation_requires_one_plan_check_per_criterion_and_output() -> None:
    spec = make_spec(outputs=2)
    short = spec.evaluation_plan.model_copy(
        update={"expectations": spec.evaluation_plan.expectations[:1]}
    )
    with pytest.raises(ValidationError, match="each output once"):
        FixtureTaskSpec.model_validate(_replace(spec, evaluation_plan=short))


def test_spec_digest_is_stable_and_binds_every_input() -> None:
    first = make_spec(outputs=2)
    assert first.digest == make_spec(outputs=2).digest
    assert first.digest != make_spec(outputs=1).digest
    assert first.digest != make_spec(outputs=2, goal="A different goal for the Task.").digest
    restored = FixtureTaskSpec.model_validate_json(first.model_dump_json())
    assert restored == first and restored.digest == first.digest
    assert restored.outputs[1].content == CONTENTS[1]


def test_observation_requires_facts_that_match_its_status() -> None:
    digest = "0" * 64
    with pytest.raises(ValidationError):
        FixtureTaskObservation(spec_digest=digest, status="BUSY", task_storage_revision=1)
    with pytest.raises(ValidationError):
        FixtureTaskObservation(spec_digest=digest, status="CLOSED")
    with pytest.raises(ValidationError):
        FixtureTaskObservation(
            spec_digest=digest,
            status="WAITING_RECONCILIATION",
            task_state="COMPLETED",
            task_storage_revision=1,
            run_storage_revision=1,
        )
    assert FixtureTaskObservation(spec_digest=digest, status="BUSY").task_state is None


def _other_snapshot() -> Any:
    return make_config().model_copy(update={"snapshot_id": "snapshot.other"})


def _conflicting_specs() -> dict[str, Callable[[], FixtureTaskSpec]]:
    def other_goal() -> FixtureTaskSpec:
        return make_spec(goal="A different goal for the same Task.")

    def other_snapshot_id() -> FixtureTaskSpec:
        return make_spec(config=_other_snapshot())

    def other_project_revision() -> FixtureTaskSpec:
        config = make_config()
        project = config.project.model_copy(update={"name": "Another name"})
        return make_spec(config=config.model_copy(update={"project": project}))

    def other_snapshot_content() -> FixtureTaskSpec:
        config = make_config()
        text = config.global_instructions.model_copy(update={"text": "Changed instructions"})
        return make_spec(config=config.model_copy(update={"global_instructions": text}))

    def other_run_bundle() -> FixtureTaskSpec:
        spec = make_spec()
        step = spec.run.steps[0].model_copy(update={"description": "A different Step"})
        bundle = spec.run.model_copy(update={"steps": (step,)})
        return FixtureTaskSpec.model_validate(_replace(spec, run=bundle))

    def other_invocation_plan() -> FixtureTaskSpec:
        spec = make_spec()
        request = spec.invocation_plan.request.model_copy(update={"timeout_seconds": 31})
        plan = spec.invocation_plan.model_copy(update={"request": request})
        return FixtureTaskSpec.model_validate(_replace(spec, invocation_plan=plan))

    return {
        "task_inputs": other_goal,
        "snapshot_id": other_snapshot_id,
        "project_revision": other_project_revision,
        "snapshot_content": other_snapshot_content,
        "run_bundle": other_run_bundle,
        "invocation_plan": other_invocation_plan,
    }


@pytest.mark.parametrize("name", sorted(_conflicting_specs()))
def test_preflight_conflicts_stop_with_a_typed_error_and_write_nothing(
    tmp_path: Path, name: str
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    assert run_spec(spec, state, LedgerAdapter()).status == "CLOSED"
    before = business_fingerprint(state)
    conflicting = _conflicting_specs()[name]()
    assert conflicting.digest != spec.digest

    with pytest.raises(FixtureTaskConflict):
        run_spec(conflicting, state, ForbiddenAdapter())

    assert business_fingerprint(state) == before
    assert thread_ids(state / "task_graph.sqlite") == {f"fixture-task-v1-{spec.digest}"}
    assert open_stores(state)["configuration"].get_snapshot(
        "project.publish", "snapshot.other"
    ) is (None)


def test_a_conflicting_spec_never_stores_its_new_snapshot_in_a_partly_built_directory(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    root = prepare_root(tmp_path, "partial", spec)
    crashed = child(root, "adapter_before")
    assert crashed.returncode == 70
    state = root / "state"
    before = row_counts(state)
    conflicting = make_spec(config=_other_snapshot())

    with pytest.raises(FixtureTaskConflict):
        run_spec(conflicting, state, ForbiddenAdapter())

    # Crash recovery of the half-written files may rewrite bytes, never rows.
    assert row_counts(state) == before
    assert open_stores(state)["configuration"].get_snapshot(
        "project.publish", "snapshot.other"
    ) is (None)


@pytest.mark.parametrize("name", ["tasks.sqlite", "artifacts.sqlite", "task_graph.sqlite"])
@pytest.mark.parametrize("kind", ["symlink", "dangling", "directory"])
def test_added_state_files_reject_symlinks_and_non_regular_entries(
    tmp_path: Path, name: str, kind: str
) -> None:
    spec = make_spec()
    state = new_state(tmp_path)
    outside = tmp_path / "outside.sqlite"
    entry = state / name
    if kind == "symlink":
        outside.write_bytes(b"not touched")
        entry.symlink_to(outside)
    elif kind == "dangling":
        entry.symlink_to(outside)
    else:
        entry.mkdir()

    with pytest.raises(UnsupportedStorageFormat):
        run_spec(spec, state, ForbiddenAdapter())

    assert entry.is_symlink() or entry.is_dir()
    if kind == "symlink":
        assert outside.read_bytes() == b"not touched"
    if kind == "dangling":
        assert not outside.exists()
    assert not (state / "graph.sqlite").exists()
    assert not (state / "execution.sqlite").exists()


def test_foreign_database_in_the_task_graph_slot_is_refused_without_mutation(
    tmp_path: Path,
) -> None:
    spec = make_spec()
    bridge_state = new_state(tmp_path, "bridge")
    run_spec(spec, bridge_state, LedgerAdapter())
    state = new_state(tmp_path, "target")
    foreign = state / "task_graph.sqlite"
    foreign.write_bytes((bridge_state / "graph.sqlite").read_bytes())
    before = foreign.read_bytes()

    with pytest.raises(UnsupportedStorageFormat):
        run_spec(spec, state, ForbiddenAdapter())

    assert foreign.read_bytes() == before
    connection = RAW_CONNECT(f"file:{foreign}?mode=ro", uri=True)
    try:
        assert connection.execute("PRAGMA application_id").fetchone()[0] == 1096111175
    finally:
        connection.close()
    assert not (state / "tasks.sqlite").exists()
