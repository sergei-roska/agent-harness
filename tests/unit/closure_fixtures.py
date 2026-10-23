"""Shared real-store fixtures for the Task closure coordinator tests.

Chains run the real offline bridge, the M1-04h publisher and (optionally) the M1-04i projector over
real SQLite stores. Raw helpers write immutable facts directly into the stores, because the
publishers refuse the shapes that the negative tests need.
"""

from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from test_run_terminal_projection import (
    REPORT_AT,
    RESULT_BYTES,
    Env,
    allow_action,
    deny_action,
    fixed_clock,
    head_bundle,
    make_env,
    make_record,
    make_report,
    project,
    rewrite_run,
)

from agent_harness.contracts import ArtifactReference, TaskRecord
from agent_harness.core import (
    ArtifactCriterionResult,
    ArtifactExpectation,
    FixtureEvaluationPlan,
    TaskEvaluationReport,
    close_task,
    encode_evaluation_report,
    evaluate_fixture_task,
    publish_evaluation_report,
    publish_result_artifact,
)
from agent_harness.core.task_closure import TaskClosure
from agent_harness.providers import FakeProviderAdapter
from agent_harness.state import SQLiteTaskStore, TaskWriteRequest

OTHER_BYTES = b"other bytes for the fixture task\n"
SCENARIO = {
    "passed": "SUCCESS",
    "badbytes": "SUCCESS",
    "failed": "SUCCESS",
    "cancelled": "CANCELLATION",
}
EXPECTED_STATE = {
    "passed": "COMPLETED",
    "badbytes": "FAILED",
    "failed": "FAILED",
    "cancelled": "CANCELLED",
}
EXPECTED_RUN_STATE = {
    "passed": "COMPLETED",
    "badbytes": "COMPLETED",
    "failed": "FAILED",
    "cancelled": "CANCELLED",
}
_RAW_CONNECT = sqlite3.connect


def open_tasks(env: Env) -> SQLiteTaskStore:
    """Reopen the Task database with the closure ports the journal needs for closed Tasks."""
    assert env.driver is not None
    return SQLiteTaskStore(
        env.paths["tasks"],
        env.driver.configuration_store,
        env.execution_store,
        invocation_history=env.invocation_store,
        content_store=env.content_store,
    )


@dataclass
class Chain:
    env: Env
    kind: str
    tasks: SQLiteTaskStore
    report: Any = None
    evaluation: Any = None

    def stores(self, **overrides: Any) -> dict[str, Any]:
        """Publisher arguments over the closure-capable Task store."""
        arguments = {**self.env.stores(), "task_store": self.tasks}
        arguments.update(overrides)
        return arguments

    def closer(self, **overrides: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "task_store": self.tasks,
            "execution_store": self.env.execution_store,
            "invocation_history": self.env.invocation_store,
            "content_store": self.env.content_store,
            "fixture_test_only": True,
        }
        arguments.update(overrides)
        return arguments

    def close(self, **overrides: Any) -> TaskClosure:
        return close_task(self.env.key, **self.closer(**overrides))

    def head(self) -> Any:
        stored = self.tasks.get_task(self.env.key)
        assert stored is not None
        return stored


def run_bridge(env: Env, kind: str) -> None:
    assert env.driver is not None
    adapter = FakeProviderAdapter(fixture_test_only=True, scenario=SCENARIO[kind])  # type: ignore[arg-type]
    authorizer = deny_action if kind == "failed" else allow_action
    observation = asyncio.run(env.driver.run(env.plan, adapter, authorizer=authorizer))
    assert observation.status == "RECEIVED"


def build_chain(
    tmp_path: Path,
    kind: str,
    *,
    start: bool = True,
    publish_result: bool | None = None,
    publish_report: bool | None = None,
    project_run: bool = True,
) -> Chain:
    """Bridge, publication, evaluation, report publication and terminal Run projection."""
    env = make_env(tmp_path, driver=True, start=start)
    run_bridge(env, kind)
    with_results = kind in {"passed", "badbytes"}
    report = None
    evaluation = None
    if with_results if publish_result is None else publish_result:
        content = OTHER_BYTES if kind == "badbytes" else RESULT_BYTES
        publish_result_artifact(
            make_record(env.scope, content=content), content, clock=fixed_clock, **env.stores()
        )
        if with_results if publish_report is None else publish_report:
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
    if project_run:
        assert project(env).status == "PROJECTED"
    return Chain(env=env, kind=kind, tasks=open_tasks(env), report=report, evaluation=evaluation)


def store_fingerprint(env: Env) -> dict[str, tuple[str, dict[str, int]]]:
    """Digest and row counts of every database file; unchanged means nothing was written."""
    result: dict[str, tuple[str, dict[str, int]]] = {}
    for name, path in env.paths.items():
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        connection = _RAW_CONNECT(f"file:{path}?mode=ro", uri=True)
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


def add_raw_artifact(
    chain: Chain,
    artifact_id: str,
    content: bytes,
    *,
    category: str | None,
    media_type: str = "application/json",
) -> ArtifactReferenceHolder:
    """Write bytes, a Run artifact record and (optionally) a Task reference directly.

    The publishers refuse mismatched reports and terminal Runs; the negative tests need those
    shapes, so this helper uses the raw store write paths. category is "result", "validation" or
    None for an undeclared artifact.
    """
    env = chain.env
    record = make_record(
        env.scope,
        artifact_id=artifact_id,
        content=content,
        created_at=head_bundle(env).bundle.run.updated_at,
        media_type=media_type,
    )
    env.content_store.save_artifact(record, content)
    rewrite_run(
        env,
        lambda data: data.update(artifacts=[*data["artifacts"], record.model_dump(mode="python")]),
    )
    reference = ArtifactReference(artifact_id=artifact_id, scope=env.scope)
    if category is not None:
        head = chain.head()
        field_name = "result_artifact_refs" if category == "result" else "validation_artifact_refs"
        data = head.task.model_dump(mode="python")
        data[field_name] = [*data[field_name], reference.model_dump(mode="python")]
        data["updated_at"] = max(head.task.updated_at, record.created_at)
        chain.tasks.write_task(
            TaskWriteRequest(
                write_id=f"test.raw.{artifact_id}",
                task=TaskRecord.model_validate(data),
                current_run=head.current_run,
                evaluation_plan_sha256=head.evaluation_plan_sha256,
                reason="Declare a test artifact.",
                expected_revision=head.storage_revision,
            )
        )
    return ArtifactReferenceHolder(reference=reference, content=content)


@dataclass(frozen=True)
class ArtifactReferenceHolder:
    reference: ArtifactReference
    content: bytes


def other_plan(chain: Chain) -> FixtureEvaluationPlan:
    """A plan over the same Task input but different expected bytes (a different plan hash)."""
    env = chain.env
    original = env.evaluation_plan
    expectation = ArtifactExpectation(
        criterion_index=0,
        reference=original.expectations[0].reference,
        expected_sha256=hashlib.sha256(OTHER_BYTES).hexdigest(),
        expected_byte_count=len(OTHER_BYTES),
    )
    return FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=original.task_input_sha256,
        expectations=(expectation,),
    )


def evaluate(chain: Chain, plan: FixtureEvaluationPlan, at: Any = None) -> TaskEvaluationReport:
    head = chain.head()
    return evaluate_fixture_task(
        head.task,
        plan,
        chain.env.execution_store,
        chain.env.content_store,
        evaluated_at=REPORT_AT if at is None else at,
        fixture_test_only=True,
    )


def fabricate_report(
    chain: Chain, *, claim_pass: bool, evaluated_at: Any = None
) -> TaskEvaluationReport:
    """A schema-valid report whose results claim bytes that the Run does not hold."""
    env = chain.env
    plan = env.evaluation_plan
    expectation = plan.expectations[0]
    if claim_pass:
        actual = (expectation.expected_sha256, expectation.expected_byte_count)
    else:
        actual = (hashlib.sha256(b"claimed bytes").hexdigest(), 13)
    head = chain.head()
    return TaskEvaluationReport(
        project_id=head.task.project_id,
        task_id=head.task.task_id,
        snapshot_id=head.task.snapshot_id,
        task_input_sha256=plan.task_input_sha256,
        plan=plan,
        results=(
            ArtifactCriterionResult(
                expectation=expectation, actual_sha256=actual[0], actual_byte_count=actual[1]
            ),
        ),
        evaluated_at=REPORT_AT if evaluated_at is None else evaluated_at,
    )


def encode(report: TaskEvaluationReport) -> bytes:
    return encode_evaluation_report(report)


def later(chain: Chain, seconds: int = 1) -> Any:
    return head_bundle(chain.env).bundle.run.updated_at + timedelta(seconds=seconds)
