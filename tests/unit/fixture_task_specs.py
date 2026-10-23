"""Shared fixtures for the fixture Task graph runner tests.

Specs reuse the deterministic projection fixtures; the stores of a state directory can be reopened
with the full closure ports so a closed Task is read back through full journal validation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from test_run_terminal_projection import (
    BASE,
    EVALUATED_AT,
    REPORT_AT,
    RESULT_AT,
    build_bundle,
    make_config,
    make_journal_task,
    make_plan,
    make_record,
)

from agent_harness.contracts import (
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    RunScope,
    TaskRecord,
)
from agent_harness.core import (
    ArtifactExpectation,
    FixtureEvaluationPlan,
    FixtureTaskObservation,
    FixtureTaskOutput,
    FixtureTaskSpec,
    OfflineRunDriver,
    run_fixture_task,
    task_evaluation_input_sha256,
)
from agent_harness.providers import ActionPolicyDecision, FakeProviderAdapter
from agent_harness.providers.fake import FakeScenario
from agent_harness.state import (
    ProviderInvocationRecord,
    SQLiteArtifactContentStore,
    SQLiteTaskStore,
    StoredExecutionBundle,
    StoredTaskRecord,
)

RAW_CONNECT = sqlite3.connect
CONTENTS = (b"result bytes one\n", b"result bytes two\n")
STATE_FILES = (
    "configuration.sqlite",
    "execution.sqlite",
    "invocations.sqlite",
    "graph.sqlite",
    "tasks.sqlite",
    "artifacts.sqlite",
    "task_graph.sqlite",
)


def make_spec(
    *,
    outputs: int = 1,
    expected: Sequence[bytes] | None = None,
    report_artifact_id: str = "artifact.report",
    goal: str | None = None,
    config: ConfigurationSnapshot | None = None,
) -> FixtureTaskSpec:
    """A complete fixture Task path: one Step, one Attempt, one planned fake action."""
    config = make_config() if config is None else config
    scope = RunScope(project_id="project.publish", task_id="task.publish", run_id="run.publish")
    criteria = tuple(f"Result {index + 1} matches the fixture." for index in range(outputs))
    changes: dict[str, Any] = {"acceptance_criteria": criteria}
    if goal is not None:
        changes["goal"] = goal
    task = make_journal_task(config, **changes)
    base = build_bundle(config, scope, checkpoint=False)
    bundled = TaskRecord.model_validate(
        {
            **base.task.model_dump(mode="python"),
            "acceptance_criteria": criteria,
            "goal": task.goal,
        }
    )
    bundle = ExecutionBundle.model_validate({**base.model_dump(mode="python"), "task": bundled})

    contents = CONTENTS[:outputs]
    records = [
        make_record(
            scope,
            artifact_id=f"artifact.result{index + 1}",
            content=content,
            created_at=RESULT_AT.replace(second=index),
        )
        for index, content in enumerate(contents)
    ]
    references = [ArtifactReference(artifact_id=item.artifact_id, scope=scope) for item in records]
    pinned = TaskRecord.model_validate(
        {**task.model_dump(mode="python"), "result_artifact_refs": references}
    )
    expected_contents = tuple(expected) if expected is not None else contents
    plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(pinned),
        expectations=tuple(
            ArtifactExpectation(
                criterion_index=index,
                reference=references[index],
                expected_sha256=hashlib.sha256(expected_contents[index]).hexdigest(),
                expected_byte_count=len(expected_contents[index]),
            )
            for index in range(outputs)
        ),
    )
    return FixtureTaskSpec(
        test_only=True,
        project=config.project,
        snapshot=config,
        task=task,
        evaluation_plan=plan,
        run=bundle,
        invocation_plan=make_plan(config, scope),
        attached_at=BASE,
        outputs=tuple(
            FixtureTaskOutput(record=record, content=content)
            for record, content in zip(records, contents, strict=True)
        ),
        report_artifact_id=report_artifact_id,
        evaluated_at=EVALUATED_AT,
        report_created_at=REPORT_AT,
    )


class LedgerAdapter:
    """Fake adapter wrapper with a test-only call ledger; the runner never reads it."""

    def __init__(self, scenario: FakeScenario = "SUCCESS") -> None:
        self.inner = FakeProviderAdapter(fixture_test_only=True, scenario=scenario)
        self.calls = 0

    @property
    def capabilities(self) -> Any:
        return self.inner.capabilities

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        return await self.inner.execute(*args, **kwargs)


class ForbiddenAdapter:
    """Adapter whose use fails the test: replays must not reach a provider."""

    calls = 0

    @property
    def capabilities(self) -> Any:
        raise AssertionError("adapter capabilities were read")

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("adapter was called")


async def allow_action(_intent: Any) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=True, reason="fixture allowed")


async def deny_action(_intent: Any) -> ActionPolicyDecision:
    return ActionPolicyDecision(allowed=False, reason="fixture denied")


def run_spec(
    spec: FixtureTaskSpec,
    directory: Path,
    adapter: Any,
    *,
    authorizer: Any = allow_action,
    **keywords: Any,
) -> FixtureTaskObservation:
    return asyncio.run(
        run_fixture_task(
            spec,
            directory,
            adapter,
            authorizer=authorizer,
            fixture_test_only=True,
            **keywords,
        )
    )


def new_state(tmp_path: Path, name: str = "state") -> Path:
    directory = tmp_path / name
    directory.mkdir(parents=True)
    return directory


def open_stores(state: Path) -> dict[str, Any]:
    """Reopen every store of a state directory with the closure ports."""
    driver = OfflineRunDriver(state, fixture_test_only=True)
    content = SQLiteArtifactContentStore(state / "artifacts.sqlite")
    tasks = SQLiteTaskStore(
        state / "tasks.sqlite",
        driver.configuration_store,
        driver.execution_store,
        invocation_history=driver.invocation_store,
        content_store=content,
    )
    return {
        "driver": driver,
        "configuration": driver.configuration_store,
        "execution": driver.execution_store,
        "invocations": driver.invocation_store,
        "content": content,
        "tasks": tasks,
    }


def task_head(state: Path, spec: FixtureTaskSpec) -> StoredTaskRecord:
    head: StoredTaskRecord | None = open_stores(state)["tasks"].get_task(spec.key)
    assert head is not None
    return head


def run_head(state: Path, spec: FixtureTaskSpec) -> StoredExecutionBundle:
    head: StoredExecutionBundle | None = open_stores(state)["execution"].get_run_bundle(spec.scope)
    assert head is not None
    return head


def invocation(state: Path, spec: FixtureTaskSpec) -> ProviderInvocationRecord | None:
    record: ProviderInvocationRecord | None = open_stores(state)["invocations"].get_invocation(
        spec.invocation_plan.key
    )
    return record


def summarize(state: Path, spec: FixtureTaskSpec) -> dict[str, Any]:
    """Named comparison fields only; wall-clock values stamped by the fake are excluded."""
    stores = open_stores(state)
    head = stores["tasks"].get_task(spec.key)
    run = stores["execution"].get_run_bundle(spec.scope)
    record = stores["invocations"].get_invocation(spec.invocation_plan.key)
    assert head is not None and run is not None and record is not None
    bundle = run.bundle
    summary: dict[str, Any] = {
        "task_state": head.task.state,
        "result_refs": [item.artifact_id for item in head.task.result_artifact_refs],
        "validation_refs": [item.artifact_id for item in head.task.validation_artifact_refs],
        "task_revision": head.storage_revision,
        "run_revision": run.storage_revision,
        "run_state": bundle.run.state,
        "step_state": bundle.steps[0].state,
        "attempt_outcome": bundle.attempts[0].outcome,
        "run_artifacts": [item.artifact_id for item in bundle.artifacts],
        "invocation_phase": record.phase,
        "closure": None,
    }
    closure = head.closure
    if closure is not None:
        assert record.receipt is not None
        # The fingerprint is compared with this directory's own retained receipt only.
        assert closure.invocation_fingerprint == record.receipt.fingerprint
        evaluation = closure.evaluation
        summary["closure"] = {
            "run_state": closure.run_state,
            "attempt_id": closure.attempt_id,
            "evaluation": None
            if evaluation is None
            else {
                "outcome": evaluation.outcome,
                "plan_sha256": evaluation.plan_sha256,
                "report_artifact_id": evaluation.report_ref.artifact_id,
                "report_sha256": evaluation.report_sha256,
            },
        }
    return summary


def business_fingerprint(state: Path) -> dict[str, tuple[str, dict[str, int]]]:
    """Digest and row counts of the business stores; unchanged means nothing was written."""
    result: dict[str, tuple[str, dict[str, int]]] = {}
    for name in STATE_FILES:
        path = state / name
        if not path.exists():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        connection = RAW_CONNECT(f"file:{path}?mode=ro", uri=True)
        try:
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )
            ]
            counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in tables
            }
        finally:
            connection.close()
        result[name] = (digest, counts)
    return result


def row_counts(state: Path) -> dict[str, dict[str, int]]:
    return {name: counts for name, (_digest, counts) in business_fingerprint(state).items()}


def phase_on_disk(state: Path) -> str | None:
    """Invocation phase read raw and read-only, so a crashed directory stays untouched."""
    path = state / "invocations.sqlite"
    if not path.exists():
        return None
    connection = RAW_CONNECT(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "invocations" not in tables:
            return None
        row = connection.execute("SELECT record_json FROM invocations").fetchone()
    finally:
        connection.close()
    return None if row is None else str(json.loads(row[0])["phase"])


def thread_ids(path: Path) -> set[str]:
    connection = RAW_CONNECT(f"file:{path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT DISTINCT thread_id, checkpoint_ns FROM checkpoints"
        ).fetchall()
    finally:
        connection.close()
    assert all(namespace == "" for _thread, namespace in rows)
    return {thread for thread, _namespace in rows}
