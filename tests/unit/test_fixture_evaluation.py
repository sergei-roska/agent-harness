import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ArtifactRecord,
    ArtifactReference,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    RunRecord,
    RunScope,
    TaskRecord,
)
from agent_harness.core import (
    ArtifactCriterionResult,
    ArtifactExpectation,
    EvaluationValidationError,
    FixtureEvaluationPlan,
    TaskEvaluationReport,
    evaluate_fixture_task,
    task_evaluation_input_sha256,
)
from agent_harness.state import (
    ArtifactHistoryError,
    ExecutionWriteRequest,
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    StorageCorruptionError,
    StorageUnavailable,
    artifact_locator,
)

NOW = datetime(2026, 11, 2, 10, tzinfo=UTC)
MAX_BYTES = 16_777_216


def make_reference(
    artifact_id: str = "artifact.one", run_id: str = "run.prior", *, task_id: str = "task.test"
) -> ArtifactReference:
    return ArtifactReference(
        artifact_id=artifact_id,
        scope=RunScope(project_id="project.test", task_id=task_id, run_id=run_id),
    )


def make_artifact(
    content: bytes = b"hello fixture",
    *,
    reference: ArtifactReference | None = None,
    byte_count: int | None = None,
    digest: str | None = None,
    created_at: datetime = NOW,
) -> ArtifactRecord:
    ref = reference or make_reference()
    content_digest = digest or hashlib.sha256(content).hexdigest()
    return ArtifactRecord(
        artifact_id=ref.artifact_id,
        scope=ref.scope,
        locator=artifact_locator(content_digest),
        content_sha256=content_digest,
        byte_count=len(content) if byte_count is None else byte_count,
        media_type="text/plain",
        created_at=created_at,
    )


def make_task(
    refs: tuple[ArtifactReference, ...] | None = None,
    criteria: tuple[str, ...] = ("same criterion", "same criterion"),
    **changes: Any,
) -> TaskRecord:
    values: dict[str, Any] = {
        "project_id": "project.test",
        "task_id": "task.test",
        "snapshot_id": "snapshot.test",
        "goal": "Compare fixture evidence for cafe\u0301.",
        "constraints": ("Keep the output small.",),
        "acceptance_criteria": criteria,
        "state": "RUNNING",
        "created_at": NOW - timedelta(minutes=2),
        "updated_at": NOW,
        "result_artifact_refs": refs if refs is not None else (make_reference(),),
        "validation_artifact_refs": (),
    }
    values.update(changes)
    return TaskRecord.model_validate(values)


def make_plan(
    task: TaskRecord,
    refs: tuple[ArtifactReference, ...] | None = None,
    *,
    expected_digest: str | None = None,
    expected_count: int | None = None,
    expected_records: tuple[ArtifactRecord, ...] = (),
) -> FixtureEvaluationPlan:
    target_refs = refs if refs is not None else task.result_artifact_refs
    default = make_artifact(reference=target_refs[0])
    expectations = tuple(
        ArtifactExpectation(
            criterion_index=index,
            reference=target_refs[index % len(target_refs)],
            expected_sha256=(
                expected_digest
                or next(
                    (
                        item.content_sha256
                        for item in expected_records
                        if item.scope == target_refs[index % len(target_refs)].scope
                        and item.artifact_id == target_refs[index % len(target_refs)].artifact_id
                    ),
                    default.content_sha256,
                )
            ),
            expected_byte_count=(
                expected_count
                if expected_count is not None
                else next(
                    (
                        item.byte_count
                        for item in expected_records
                        if item.scope == target_refs[index % len(target_refs)].scope
                        and item.artifact_id == target_refs[index % len(target_refs)].artifact_id
                    ),
                    default.byte_count,
                )
            ),
        )
        for index in range(len(task.acceptance_criteria))
    )
    return FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(task),
        expectations=expectations,
    )


class MemoryHistory:
    def __init__(self, records: tuple[ArtifactRecord, ...] = ()) -> None:
        self.records = {_key_record(record): record for record in records}
        self.calls: list[ArtifactReference] = []

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        self.calls.append(reference)
        return self.records.get(_key_ref(reference))


class MemoryContent:
    def __init__(self, contents: dict[tuple[str, str, str, str], bytes]) -> None:
        self.contents = contents
        self.calls: list[ArtifactRecord] = []

    def read_artifact(self, record: ArtifactRecord) -> bytes | None:
        self.calls.append(record)
        return self.contents.get(_key_record(record))


def evaluate(
    task: TaskRecord,
    plan: FixtureEvaluationPlan,
    history: object,
    content: object,
    *,
    evaluated_at: datetime = NOW + timedelta(minutes=1),
    opted_in: bool = True,
) -> TaskEvaluationReport:
    return evaluate_fixture_task(
        task,
        plan,
        history,  # type: ignore[arg-type]
        content,  # type: ignore[arg-type]
        evaluated_at=evaluated_at,
        fixture_test_only=opted_in,
    )


def _key_ref(reference: ArtifactReference) -> tuple[str, str, str, str]:
    return (
        reference.scope.project_id,
        reference.scope.task_id,
        reference.scope.run_id,
        reference.artifact_id,
    )


def _key_record(record: ArtifactRecord) -> tuple[str, str, str, str]:
    return (
        record.scope.project_id,
        record.scope.task_id,
        record.scope.run_id,
        record.artifact_id,
    )


def test_known_success_duplicate_criterion_text_and_json_round_trips() -> None:
    task = make_task()
    content_bytes = b"hello fixture"
    record = make_artifact(content_bytes)
    history = MemoryHistory((record,))
    content = MemoryContent({_key_record(record): content_bytes})
    plan = make_plan(task)

    report = evaluate(task, plan, history, content)

    assert report.passed is True
    assert report.outcome == "PASSED"
    assert task.state == "RUNNING"
    assert [result.expectation.criterion_index for result in report.results] == [0, 1]
    assert all(result.passed for result in report.results)
    assert len(history.calls) == 1
    assert len(content.calls) == 1
    assert TaskEvaluationReport.model_validate_json(report.model_dump_json()) == report
    assert FixtureEvaluationPlan.model_validate_json(plan.model_dump_json()).plan_sha256 == (
        plan.plan_sha256
    )
    assert "passed" not in report.model_dump(mode="json")
    assert TaskEvaluationReport.model_json_schema()["properties"]["results"]


@pytest.mark.parametrize(
    ("expected_digest", "expected_count"),
    (("0" * 64, None), (None, len(b"hello fixture") + 1)),
)
def test_wrong_digest_or_size_yields_failed_observation(
    expected_digest: str | None, expected_count: int | None
) -> None:
    task = make_task(criteria=("check",))
    content_bytes = b"hello fixture"
    record = make_artifact(content_bytes)
    plan = make_plan(task, expected_digest=expected_digest, expected_count=expected_count)

    report = evaluate(
        task,
        plan,
        MemoryHistory((record,)),
        MemoryContent({_key_record(record): content_bytes}),
    )

    assert report.passed is False
    assert report.outcome == "FAILED"
    assert report.results[0].actual_sha256 == record.content_sha256
    assert report.results[0].actual_byte_count == len(content_bytes)


def test_contracts_are_strict_frozen_and_reject_computed_fact_injection() -> None:
    task = make_task(criteria=("check",))
    plan = make_plan(task)
    result = ArtifactCriterionResult(
        expectation=plan.expectations[0],
        actual_sha256=plan.expectations[0].expected_sha256,
        actual_byte_count=plan.expectations[0].expected_byte_count,
    )
    report = TaskEvaluationReport(
        project_id=task.project_id,
        task_id=task.task_id,
        snapshot_id=task.snapshot_id,
        task_input_sha256=plan.task_input_sha256,
        plan=plan,
        results=(result,),
        evaluated_at=NOW + timedelta(minutes=1),
    )
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan.model_validate({**plan.model_dump(), "test_only": 1})
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan.model_validate(
            {
                "test_only": 1,
                "task_input_sha256": plan.task_input_sha256,
                "expectations": [item.model_dump() for item in plan.expectations],
            }
        )
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan.model_validate({**plan.model_dump(), "schema_version": True})
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan.model_validate({**plan.model_dump(), "plan_sha256": plan.plan_sha256})
    with pytest.raises(ValidationError):
        TaskEvaluationReport.model_validate({**report.model_dump(), "passed": True})
    with pytest.raises(ValidationError):
        ArtifactCriterionResult.model_validate({**result.model_dump(), "passed": True})
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan.model_validate({**plan.model_dump(), "test_only": 1.0})
    with pytest.raises(ValidationError):
        TaskEvaluationReport.model_validate({**report.model_dump(), "evaluator_version": True})
    with pytest.raises(ValidationError):
        TaskEvaluationReport.model_validate({**report.model_dump(), "evaluator_version": 1.0})
    with pytest.raises(ValidationError):
        TaskEvaluationReport.model_validate(
            {**report.model_dump(), "evaluator_id": "other-evaluator"}
        )
    with pytest.raises(ValidationError):
        ArtifactExpectation.model_validate(
            {
                **plan.expectations[0].model_dump(),
                "criterion_index": True,
            }
        )
    with pytest.raises(ValidationError):
        ArtifactExpectation.model_validate(
            {**plan.expectations[0].model_dump(), "expected_byte_count": 1.0}
        )
    with pytest.raises(ValidationError):
        ArtifactExpectation.model_validate(
            {**plan.expectations[0].model_dump(), "expected_sha256": "A" * 64}
        )
    with pytest.raises(ValidationError):
        ArtifactExpectation.model_validate(
            {**plan.expectations[0].model_dump(), "expected_byte_count": MAX_BYTES + 1}
        )
    with pytest.raises(ValidationError):
        setattr(plan.expectations[0], "criterion_index", 3)


def test_evaluation_revalidates_model_copy_escape_hatches() -> None:
    task = make_task(criteria=("check",))
    record = make_artifact()
    history = MemoryHistory((record,))
    content = MemoryContent({_key_record(record): b"hello fixture"})
    invalid_plan = make_plan(task).model_copy(update={"task_input_sha256": "invalid"})
    with pytest.raises(EvaluationValidationError):
        evaluate(task, invalid_plan, history, content)
    invalid_task = task.model_copy(update={"state": "COMPLETED"})
    with pytest.raises(EvaluationValidationError):
        evaluate(invalid_task, make_plan(task), history, content)


def test_canonical_task_pin_tracks_immutable_inputs_only() -> None:
    task = make_task(criteria=("first",))
    baseline = task_evaluation_input_sha256(task)
    excluded_changes = task.model_copy(
        update={
            "state": "RECOVERING",
            "updated_at": NOW + timedelta(hours=1),
            "validation_artifact_refs": (make_reference("artifact.validation"),),
        }
    )
    assert task_evaluation_input_sha256(excluded_changes) == baseline
    completed_changes = task.model_copy(
        update={
            "state": "COMPLETED",
            "updated_at": NOW + timedelta(hours=1),
            "finished_at": NOW + timedelta(hours=1),
            "validation_artifact_refs": (make_reference("artifact.validation"),),
        }
    )
    assert task_evaluation_input_sha256(completed_changes) == baseline
    assert (
        task_evaluation_input_sha256(
            task.model_copy(update={"goal": "A different immutable goal."})
        )
        != baseline
    )
    assert (
        task_evaluation_input_sha256(
            task.model_copy(update={"acceptance_criteria": ("different",)})
        )
        != baseline
    )
    unicode_task = task.model_copy(update={"goal": "Compare the result for caf\u00e9."})
    decomposed_task = task.model_copy(update={"goal": "Compare the result for cafe\u0301."})
    assert task_evaluation_input_sha256(unicode_task) != task_evaluation_input_sha256(
        decomposed_task
    )
    changed_reference = task.model_copy(
        update={"result_artifact_refs": (make_reference("artifact.changed"),)}
    )
    assert task_evaluation_input_sha256(changed_reference) != baseline
    plan = make_plan(task)
    changed_plan = plan.model_copy(
        update={
            "expectations": (
                plan.expectations[0].model_copy(
                    update={"expected_byte_count": plan.expectations[0].expected_byte_count + 1}
                ),
            )
        }
    )
    assert plan.plan_sha256 != changed_plan.plan_sha256


def test_fixture_gate_and_wrong_input_pin_precede_port_io() -> None:
    task = make_task(criteria=("check",))
    record = make_artifact()
    history = MemoryHistory((record,))
    content = MemoryContent({_key_record(record): b"hello fixture"})
    with pytest.raises(EvaluationValidationError):
        evaluate(task, make_plan(task), history, content, opted_in=False)
    with pytest.raises(EvaluationValidationError):
        evaluate_fixture_task(
            task,
            make_plan(task),
            history,
            cast(Any, content),
            evaluated_at=NOW + timedelta(minutes=1),
            fixture_test_only=cast(bool, 1),
        )
    assert history.calls == []
    assert content.calls == []

    one_criterion = make_task(criteria=("one",))
    one_plan = make_plan(one_criterion)
    extra_expectation = one_plan.expectations[0].model_copy(update={"criterion_index": 1})
    extra_plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=one_plan.task_input_sha256,
        expectations=(one_plan.expectations[0], extra_expectation),
    )
    with pytest.raises(EvaluationValidationError):
        evaluate(one_criterion, extra_plan, history, content)
    assert history.calls == []

    wrong_task = task.model_copy(update={"goal": "Changed target."})
    with pytest.raises(EvaluationValidationError):
        evaluate(wrong_task, make_plan(task), history, content)
    assert history.calls == []
    assert content.calls == []

    ineligible_task = task.model_copy(update={"state": "PENDING"})
    with pytest.raises(EvaluationValidationError):
        evaluate(ineligible_task, make_plan(task), history, content)
    assert history.calls == []
    assert content.calls == []


def test_coverage_rejects_missing_extra_duplicate_and_cross_scope_refs() -> None:
    task = make_task(criteria=("one", "two"))
    record = make_artifact()
    history = MemoryHistory((record,))
    content = MemoryContent({_key_record(record): b"hello fixture"})

    one_expectation = make_plan(task).expectations[0]
    noncontiguous = FixtureEvaluationPlan.model_construct(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(task),
        expectations=(
            one_expectation,
            one_expectation.model_copy(update={"criterion_index": 2}),
        ),
    )
    with pytest.raises(EvaluationValidationError):
        evaluate(task, noncontiguous, history, content)

    missing_coverage_plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(task),
        expectations=(one_expectation,),
    )
    with pytest.raises(EvaluationValidationError):
        evaluate(task, missing_coverage_plan, history, content)

    undeclared = make_reference("artifact.undeclared")
    wrong_ref_plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(task),
        expectations=(
            ArtifactExpectation(
                criterion_index=0,
                reference=undeclared,
                expected_sha256=record.content_sha256,
                expected_byte_count=record.byte_count,
            ),
            make_plan(task).expectations[1],
        ),
    )
    with pytest.raises(EvaluationValidationError):
        evaluate(task, wrong_ref_plan, history, content)

    duplicate_ref_task = make_task(
        criteria=("one", "two"), refs=(make_reference(), make_reference())
    )
    with pytest.raises(EvaluationValidationError):
        evaluate(duplicate_ref_task, make_plan(duplicate_ref_task), history, content)
    assert history.calls == []

    cross_scope = make_reference(task_id="task.other")
    cross_task = make_task(criteria=("check",), refs=(cross_scope,))
    with pytest.raises(EvaluationValidationError):
        evaluate(cross_task, make_plan(cross_task), history, content)
    assert history.calls == []


def test_plan_enforces_check_count_and_report_rejects_order_mismatch() -> None:
    task = make_task(criteria=tuple("criterion" for _ in range(65)))
    reference = make_reference()
    expected = make_artifact()
    one_check = ArtifactExpectation(
        criterion_index=0,
        reference=reference,
        expected_sha256=expected.content_sha256,
        expected_byte_count=expected.byte_count,
    )
    too_many = (one_check,) * 65
    with pytest.raises(ValidationError):
        FixtureEvaluationPlan(
            test_only=True,
            task_input_sha256=task_evaluation_input_sha256(task),
            expectations=too_many,
        )

    two_task = make_task(criteria=("a", "b"))
    plan = make_plan(two_task)
    result = ArtifactCriterionResult(
        expectation=plan.expectations[0],
        actual_sha256=expected.content_sha256,
        actual_byte_count=expected.byte_count,
    )
    with pytest.raises(ValidationError):
        TaskEvaluationReport(
            project_id=two_task.project_id,
            task_id=two_task.task_id,
            snapshot_id=two_task.snapshot_id,
            task_input_sha256=plan.task_input_sha256,
            plan=plan,
            results=(result, result.model_copy(update={"expectation": plan.expectations[0]})),
            evaluated_at=NOW + timedelta(minutes=1),
        )


def test_missing_corrupt_and_dishonest_actual_content_fail_closed() -> None:
    task = make_task(criteria=("check",))
    record = make_artifact()
    plan = make_plan(task)
    with pytest.raises(ArtifactHistoryError):
        evaluate(task, plan, MemoryHistory(), MemoryContent({}))
    with pytest.raises(StorageUnavailable):
        evaluate(task, plan, MemoryHistory((record,)), MemoryContent({}))

    class DishonestContent:
        def read_artifact(self, value: ArtifactRecord) -> bytes:
            return b"wrong length"  # Deliberately not the retained bytes.

    with pytest.raises(StorageCorruptionError):
        evaluate(task, plan, MemoryHistory((record,)), DishonestContent())

    class SameLengthDishonestContent:
        def read_artifact(self, value: ArtifactRecord) -> bytes:
            return b"x" * record.byte_count

    with pytest.raises(StorageCorruptionError):
        evaluate(task, plan, MemoryHistory((record,)), SameLengthDishonestContent())

    corrupt = record.model_copy(update={"locator": "/tmp/untrusted"})
    with pytest.raises(ArtifactHistoryError):
        evaluate(task, plan, MemoryHistory((corrupt,)), MemoryContent({}))


def test_scope_metadata_mismatch_and_chronology_are_rejected() -> None:
    task = make_task(criteria=("check",))
    record = make_artifact()
    wrong_scope_record = record.model_copy(
        update={
            "scope": RunScope(project_id="project.other", task_id="task.test", run_id="run.prior")
        }
    )

    class MismatchedHistory:
        def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord:
            return wrong_scope_record

    with pytest.raises(ArtifactHistoryError):
        evaluate(task, make_plan(task), MismatchedHistory(), MemoryContent({}))

    future_record = make_artifact(created_at=NOW + timedelta(minutes=2))
    with pytest.raises(EvaluationValidationError):
        evaluate(task, make_plan(task), MemoryHistory((future_record,)), MemoryContent({}))
    with pytest.raises(EvaluationValidationError):
        evaluate(
            task,
            make_plan(task),
            MemoryHistory((record,)),
            MemoryContent({}),
            evaluated_at=NOW - timedelta(seconds=1),
        )
    with pytest.raises(EvaluationValidationError):
        evaluate(
            task,
            make_plan(task),
            MemoryHistory((record,)),
            MemoryContent({}),
            evaluated_at=NOW.replace(tzinfo=None),
        )


def test_total_actual_byte_budget_is_checked_before_content_reads() -> None:
    references = (make_reference("artifact.large.a"), make_reference("artifact.large.b"))
    task = make_task(criteria=("first", "second"), refs=references)
    each = MAX_BYTES // 2 + 1
    records = tuple(
        make_artifact(
            b"",
            reference=reference,
            byte_count=each,
            digest=hashlib.sha256(str(index).encode("ascii")).hexdigest(),
        )
        for index, reference in enumerate(references)
    )
    history = MemoryHistory(records)
    content = MemoryContent({})
    with pytest.raises(EvaluationValidationError, match="budget"):
        evaluate(task, make_plan(task), history, content)
    assert len(history.calls) == 2
    assert content.calls == []


def test_history_metadata_is_pinned_and_each_distinct_content_read_once() -> None:
    references = (make_reference("artifact.pin.a"), make_reference("artifact.pin.b"))
    task = make_task(criteria=("first", "second", "repeat"), refs=references)
    contents = (b"first result", b"second result")
    records = tuple(
        make_artifact(content, reference=reference)
        for content, reference in zip(contents, references, strict=True)
    )

    class ChangingHistory:
        def __init__(self) -> None:
            self.calls: list[ArtifactReference] = []

        def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
            self.calls.append(reference)
            original = next(item for item in records if item.artifact_id == reference.artifact_id)
            if len(self.calls) > len(references):
                return original.model_copy(update={"content_sha256": "0" * 64})
            return original

    history = ChangingHistory()
    content = MemoryContent(
        {_key_record(record): value for record, value in zip(records, contents, strict=True)}
    )
    report = evaluate(task, make_plan(task, expected_records=records), history, content)
    assert report.passed is True
    assert len(history.calls) == 2
    assert len(content.calls) == 2
    assert [result.actual_byte_count for result in report.results] == [
        len(contents[0]),
        len(contents[1]),
        len(contents[0]),
    ]


def _snapshot() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id="project.test",
        config_revision=1,
        name="Evaluation project",
        workspace_ref="workspace:test",
        project_type="test",
        enabled_role_ids=("role.test",),
        enabled_agent_ids=("agent.test",),
    )
    role = RoleDefinition(role_id="role.test", revision=1, name="Test role")
    profile = AccountProfile(
        profile_id="profile.test", revision=1, name="Test profile", provider_id="provider.test"
    )
    agent = AgentDefinition(
        agent_id="agent.test",
        revision=1,
        name="Test agent",
        role_id="role.test",
        role_revision=1,
        provider_id="provider.test",
        profile_id="profile.test",
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.test",
        created_at=NOW - timedelta(minutes=3),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.test", revision=1, text="Fixture only."
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def _bundle(
    snapshot: ConfigurationSnapshot,
    scope: RunScope,
    *,
    references: tuple[ArtifactReference, ...] = (),
    artifacts: tuple[ArtifactRecord, ...] = (),
) -> ExecutionBundle:
    return ExecutionBundle(
        snapshot=snapshot,
        task=TaskRecord(
            project_id=scope.project_id,
            task_id=scope.task_id,
            snapshot_id=snapshot.snapshot_id,
            goal="Compare stored prior-run evidence.",
            acceptance_criteria=("match bytes",),
            state="RUNNING",
            created_at=NOW - timedelta(minutes=2),
            updated_at=NOW,
            result_artifact_refs=references,
        ),
        run=RunRecord(
            scope=scope,
            snapshot_id=snapshot.snapshot_id,
            state="RUNNING",
            created_at=NOW - timedelta(minutes=1),
            updated_at=NOW,
        ),
        artifacts=artifacts,
    )


def test_real_sqlite_prior_run_history_and_content_integration(tmp_path: Path) -> None:
    snapshot = _snapshot()
    config = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    config.save_project_revision(snapshot.project, None)
    config.save_snapshot(snapshot)
    history = SQLiteExecutionStore(tmp_path / "execution.sqlite", config)
    content_store = SQLiteArtifactContentStore(tmp_path / "artifact-content.sqlite")
    prior_scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.prior")
    reference = ArtifactReference(artifact_id="artifact.prior", scope=prior_scope)
    content_bytes = "r\u00e9sultat\u00e9".encode("utf-8")
    artifact_record = make_artifact(content_bytes, reference=reference)
    history.write_run_bundle(
        ExecutionWriteRequest(
            write_id="write.prior",
            bundle=_bundle(snapshot, prior_scope, artifacts=(artifact_record,)),
        )
    )
    content_store.save_artifact(artifact_record, content_bytes)
    current_scope = RunScope(project_id="project.test", task_id="task.test", run_id="run.current")
    current_bundle = _bundle(snapshot, current_scope, references=(reference,))
    history.write_run_bundle(ExecutionWriteRequest(write_id="write.current", bundle=current_bundle))
    task = current_bundle.task
    plan = make_plan(
        task,
        expected_digest=artifact_record.content_sha256,
        expected_count=len(content_bytes),
    )

    report = evaluate(
        task,
        plan,
        history,
        content_store,
        evaluated_at=NOW + timedelta(minutes=1),
    )

    assert report.passed is True
    assert report.results[0].actual_sha256 == hashlib.sha256(content_bytes).hexdigest()
    assert report.results[0].actual_byte_count == len(content_bytes)
    stored = history.get_run_bundle(current_scope)
    assert stored is not None
    assert stored.bundle.task == task
