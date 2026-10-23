from datetime import UTC, datetime, timedelta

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
from agent_harness.state import (
    ArtifactHistoryError,
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    ResolvedTaskArtifacts,
    StoredExecutionBundle,
    resolve_task_artifacts,
    validate_execution_write_receipt,
)

NOW = datetime(2026, 11, 1, 10, tzinfo=UTC)
PROJECT_ID = "project.fixture"
TASK_ID = "task.fixture"
RUN_ID = "run.current"


def make_scope(run_id: str = RUN_ID, **changes: str) -> RunScope:
    values = {"project_id": PROJECT_ID, "task_id": TASK_ID, "run_id": run_id}
    values.update(changes)
    return RunScope.model_validate(values)


def make_snapshot() -> ConfigurationSnapshot:
    project = ProjectDefinition(
        project_id=PROJECT_ID,
        config_revision=1,
        name="Execution fixture project",
        workspace_ref="workspace:fixture",
        project_type="test project",
        enabled_role_ids=("role.fixture",),
        enabled_agent_ids=("agent.fixture",),
    )
    role = RoleDefinition(role_id="role.fixture", revision=1, name="Fixture Role")
    agent = AgentDefinition(
        agent_id="agent.fixture",
        revision=1,
        name="Fixture Agent",
        role_id=role.role_id,
        role_revision=1,
        provider_id="provider.fixture",
        profile_id="profile.fixture",
    )
    profile = AccountProfile(
        profile_id="profile.fixture",
        revision=1,
        name="Fixture Profile",
        provider_id="provider.fixture",
    )
    return ConfigurationSnapshot(
        snapshot_id="snapshot.fixture",
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.fixture", revision=1, text="Test fixture only."
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_bundle(**changes: object) -> ExecutionBundle:
    snapshot = make_snapshot()
    task = TaskRecord(
        task_id=TASK_ID,
        project_id=PROJECT_ID,
        snapshot_id=snapshot.snapshot_id,
        goal="Inspect a fixture.",
        created_at=NOW,
        updated_at=NOW,
    )
    run = RunRecord(
        scope=make_scope(),
        snapshot_id=snapshot.snapshot_id,
        state="PENDING",
        created_at=NOW,
        updated_at=NOW,
    )
    values: dict[str, object] = {"snapshot": snapshot, "task": task, "run": run}
    values.update(changes)
    return ExecutionBundle.model_validate(values)


def make_artifact(artifact_id: str = "artifact.fixture", run_id: str = RUN_ID) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_id=artifact_id,
        scope=make_scope(run_id),
        locator=f"artifact:{artifact_id}",
        content_sha256="a" * 64,
        byte_count=0,
        created_at=NOW,
    )


class FakeHistory:
    def __init__(self, artifacts: tuple[ArtifactRecord, ...] = ()) -> None:
        self.artifacts = {artifact.artifact_id: artifact for artifact in artifacts}
        self.references: list[ArtifactReference] = []

    def get_artifact(self, reference: ArtifactReference) -> ArtifactRecord | None:
        self.references.append(reference)
        return self.artifacts.get(reference.artifact_id)


def test_execution_storage_models_are_strict_immutable_and_round_trip() -> None:
    bundle = make_bundle()
    stored = StoredExecutionBundle(storage_revision=1, bundle=bundle)
    request = ExecutionWriteRequest(write_id="write.first", bundle=bundle, expected_revision=None)
    receipt = ExecutionWriteReceipt(
        write_id=request.write_id, stored=stored, committed_at=NOW + timedelta(seconds=1)
    )

    assert StoredExecutionBundle.model_validate_json(stored.model_dump_json()) == stored
    assert stored.scope == bundle.run.scope
    assert request.expected_revision is None
    assert ExecutionWriteRequest.model_validate_json(request.model_dump_json()) == request
    assert ExecutionWriteReceipt.model_validate_json(receipt.model_dump_json()) == receipt
    revision_schema = StoredExecutionBundle.model_json_schema()["properties"]["storage_revision"]
    assert revision_schema["exclusiveMinimum"] == 0
    with pytest.raises(ValidationError):
        StoredExecutionBundle.model_validate({**stored.model_dump(), "schema_version": True})
    with pytest.raises(ValidationError):
        StoredExecutionBundle(storage_revision=True, bundle=bundle)
    with pytest.raises(ValidationError):
        StoredExecutionBundle.model_validate({**stored.model_dump(), "unknown": "field"})
    with pytest.raises(ValidationError):
        StoredExecutionBundle(storage_revision=0, bundle=bundle)
    with pytest.raises(ValidationError):
        ExecutionWriteRequest(write_id="write.bad", bundle=bundle, expected_revision=True)
    with pytest.raises(ValidationError):
        ExecutionWriteRequest(write_id="Bad ID", bundle=bundle)
    with pytest.raises(ValidationError):
        ExecutionWriteReceipt.model_validate(
            {"write_id": "write.bad", "stored": stored, "committed_at": "2026-11-01T10:00:00"}
        )
    with pytest.raises((ValidationError, TypeError)):
        stored.bundle.steps += ()
    with pytest.raises(ValidationError):
        stored.storage_revision = 2
    assert receipt.committed_at.utcoffset() == timedelta(0)


def test_execution_bundle_detaches_list_inputs_into_frozen_tuples() -> None:
    steps: list[object] = []
    bundle = make_bundle(steps=steps)
    steps.append("caller mutation")
    assert bundle.steps == ()
    assert isinstance(bundle.steps, tuple)


def test_request_receipt_validator_checks_complete_content_scope_revision_and_id() -> None:
    bundle = make_bundle()
    request = ExecutionWriteRequest(write_id="write.first", bundle=bundle, expected_revision=None)
    receipt = ExecutionWriteReceipt(
        write_id=request.write_id,
        stored=StoredExecutionBundle(storage_revision=1, bundle=bundle),
        committed_at=NOW,
    )
    validate_execution_write_receipt(request, receipt)
    next_request = ExecutionWriteRequest(write_id="write.next", bundle=bundle, expected_revision=4)
    next_receipt = receipt.model_copy(
        update={
            "write_id": "write.next",
            "stored": StoredExecutionBundle(storage_revision=5, bundle=bundle),
        }
    )
    validate_execution_write_receipt(next_request, next_receipt)

    wrong_bundle = make_bundle(
        run=RunRecord(
            scope=make_scope("run.other"),
            snapshot_id="snapshot.fixture",
            state="PENDING",
            created_at=NOW,
            updated_at=NOW,
        )
    )
    mismatches = (
        receipt.model_copy(update={"write_id": "write.other"}),
        receipt.model_copy(
            update={"stored": StoredExecutionBundle(storage_revision=2, bundle=bundle)}
        ),
        receipt.model_copy(
            update={"stored": StoredExecutionBundle(storage_revision=1, bundle=wrong_bundle)}
        ),
    )
    for mismatched in mismatches:
        with pytest.raises(ValueError):
            validate_execution_write_receipt(request, mismatched)


def test_resolver_preserves_categories_order_and_exact_current_and_prior_runs() -> None:
    current = make_artifact("artifact.current")
    previous = make_artifact("artifact.previous", run_id="run.previous")
    final = make_artifact("artifact.final", run_id="run.final")
    task = TaskRecord(
        task_id=TASK_ID,
        project_id=PROJECT_ID,
        snapshot_id="snapshot.fixture",
        goal="Inspect a fixture.",
        created_at=NOW,
        updated_at=NOW,
        result_artifact_refs=(
            ArtifactReference(artifact_id=previous.artifact_id, scope=previous.scope),
            ArtifactReference(artifact_id=current.artifact_id, scope=current.scope),
        ),
        validation_artifact_refs=(
            ArtifactReference(artifact_id=final.artifact_id, scope=final.scope),
            ArtifactReference(artifact_id=previous.artifact_id, scope=previous.scope),
        ),
    )
    history = FakeHistory((current, previous, final))
    resolved = resolve_task_artifacts(task, history)

    assert resolved == ResolvedTaskArtifacts(
        result_artifacts=(previous, current), validation_artifacts=(final, previous)
    )
    assert history.references == [
        task.result_artifact_refs[0],
        task.result_artifact_refs[1],
        task.validation_artifact_refs[0],
        task.validation_artifact_refs[1],
    ]


@pytest.mark.parametrize(
    ("reference", "returned"),
    [
        (ArtifactReference(artifact_id="artifact.missing", scope=make_scope("run.previous")), None),
        (
            ArtifactReference(artifact_id="artifact.expected", scope=make_scope("run.previous")),
            make_artifact("artifact.other", run_id="run.previous"),
        ),
        (
            ArtifactReference(artifact_id="artifact.expected", scope=make_scope("run.previous")),
            make_artifact("artifact.expected", run_id="run.other"),
        ),
        (
            ArtifactReference(artifact_id="artifact.expected", scope=make_scope("run.previous")),
            ArtifactRecord(
                artifact_id="artifact.expected",
                scope=make_scope("run.previous", project_id="project.other"),
                locator="artifact:expected",
                content_sha256="a" * 64,
                byte_count=0,
                created_at=NOW,
            ),
        ),
        (
            ArtifactReference(artifact_id="artifact.expected", scope=make_scope("run.previous")),
            ArtifactRecord(
                artifact_id="artifact.expected",
                scope=make_scope("run.previous", task_id="task.other"),
                locator="artifact:expected",
                content_sha256="a" * 64,
                byte_count=0,
                created_at=NOW,
            ),
        ),
    ],
)
def test_resolver_rejects_missing_or_wrong_returned_identity(
    reference: ArtifactReference, returned: ArtifactRecord | None
) -> None:
    task = TaskRecord(
        task_id=TASK_ID,
        project_id=PROJECT_ID,
        snapshot_id="snapshot.fixture",
        goal="Inspect a fixture.",
        created_at=NOW,
        updated_at=NOW,
        result_artifact_refs=(reference,),
    )
    history = FakeHistory(() if returned is None else (returned,))
    if returned is not None:
        history.artifacts[reference.artifact_id] = returned
    with pytest.raises(ArtifactHistoryError):
        resolve_task_artifacts(task, history)


@pytest.mark.parametrize(
    "scope",
    (
        make_scope("run.previous", project_id="project.other"),
        make_scope("run.previous", task_id="task.other"),
    ),
)
def test_resolver_rejects_reference_outside_task_lineage_without_lookup(scope: RunScope) -> None:
    reference = ArtifactReference(artifact_id="artifact.foreign", scope=scope)
    task = TaskRecord(
        task_id=TASK_ID,
        project_id=PROJECT_ID,
        snapshot_id="snapshot.fixture",
        goal="Inspect a fixture.",
        created_at=NOW,
        updated_at=NOW,
        result_artifact_refs=(reference,),
    )
    history = FakeHistory()
    with pytest.raises(ArtifactHistoryError):
        resolve_task_artifacts(task, history)
    assert history.references == []
