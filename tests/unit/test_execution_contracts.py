import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from agent_harness.contracts import (
    AccountProfile,
    ActionIntent,
    ActionRecord,
    AgentDefinition,
    ApprovalBinding,
    ApprovalRecord,
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)

NOW = datetime(2026, 11, 1, 10, tzinfo=UTC)
PROJECT_ID = "project.fixture"
TASK_ID = "task.fixture"
RUN_ID = "run.current"
SNAPSHOT_ID = "snapshot.fixture"
AGENT_ID = "agent.fixture"


def make_scope(**changes: str) -> RunScope:
    values = {"project_id": PROJECT_ID, "task_id": TASK_ID, "run_id": RUN_ID}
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
        enabled_agent_ids=(AGENT_ID,),
    )
    role = RoleDefinition(
        role_id="role.fixture",
        revision=1,
        name="Test-only execution fixture Role",
    )
    agent = AgentDefinition(
        agent_id=AGENT_ID,
        revision=1,
        name="Test-only execution fixture Agent",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id="provider.fixture",
        profile_id="profile.fixture",
    )
    profile = AccountProfile(
        profile_id="profile.fixture",
        revision=1,
        name="Test-only execution fixture Profile",
        provider_id=agent.provider_id,
    )
    return ConfigurationSnapshot(
        snapshot_id=SNAPSHOT_ID,
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.fixture",
            revision=1,
            text="Test fixture only.",
        ),
        project=project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


def make_task(**changes: Any) -> TaskRecord:
    values: dict[str, Any] = {
        "task_id": TASK_ID,
        "project_id": PROJECT_ID,
        "snapshot_id": SNAPSHOT_ID,
        "goal": "Inspect a test fixture.",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return TaskRecord.model_validate(values)


def make_run(**changes: Any) -> RunRecord:
    values: dict[str, Any] = {
        "scope": make_scope(),
        "snapshot_id": SNAPSHOT_ID,
        "state": "PENDING",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return RunRecord.model_validate(values)


def make_step(**changes: Any) -> StepRecord:
    values: dict[str, Any] = {
        "step_id": "step.fixture",
        "scope": make_scope(),
        "description": "Inspect the fixture.",
        "agent_id": AGENT_ID,
        "state": "PENDING",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return StepRecord.model_validate(values)


def make_attempt(**changes: Any) -> AttemptRecord:
    values: dict[str, Any] = {
        "attempt_id": "attempt.fixture",
        "scope": make_scope(),
        "step_id": "step.fixture",
        "agent_id": AGENT_ID,
        "provider_id": "provider.fixture",
        "profile_id": "profile.fixture",
        "attempt_number": 1,
        "outcome": "PENDING",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return AttemptRecord.model_validate(values)


def make_intent(**changes: Any) -> ActionIntent:
    values: dict[str, Any] = {
        "action_id": "action.fixture",
        "scope": make_scope(),
        "step_id": "step.fixture",
        "attempt_id": "attempt.fixture",
        "agent_id": AGENT_ID,
        "snapshot_id": SNAPSHOT_ID,
        "operation": "inspect",
        "target": "fixture:item",
        "arguments_json": '{"z": "\\u03c0", "a": 1}',
    }
    values.update(changes)
    return ActionIntent.model_validate(values)


def make_action(**changes: Any) -> ActionRecord:
    values: dict[str, Any] = {
        "intent": make_intent(),
        "outcome": "PLANNED",
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(changes)
    return ActionRecord.model_validate(values)


def make_artifact(**changes: Any) -> ArtifactRecord:
    values: dict[str, Any] = {
        "artifact_id": "artifact.fixture",
        "scope": make_scope(),
        "locator": "artifact:fixture",
        "content_sha256": "a" * 64,
        "byte_count": 0,
        "created_at": NOW,
    }
    values.update(changes)
    return ArtifactRecord.model_validate(values)


def make_bundle(**changes: Any) -> ExecutionBundle:
    values: dict[str, Any] = {
        "snapshot": make_snapshot(),
        "task": make_task(),
        "run": make_run(),
    }
    values.update(changes)
    return ExecutionBundle.model_validate(values)


def test_pending_bundle_with_unknown_attempt_round_trips_and_exports_schema() -> None:
    step = make_step(state="RUNNING", updated_at=NOW + timedelta(minutes=2))
    attempt = make_attempt(
        outcome="UNKNOWN",
        started_at=NOW,
        updated_at=NOW + timedelta(minutes=2),
    )
    task = make_task(state="RUNNING", updated_at=NOW + timedelta(minutes=2))
    run = make_run(state="RUNNING", updated_at=NOW + timedelta(minutes=2))
    bundle = make_bundle(task=task, run=run, steps=(step,), attempts=(attempt,))

    restored = ExecutionBundle.model_validate_json(bundle.model_dump_json())
    schema = ExecutionBundle.model_json_schema()

    assert restored == bundle
    assert restored.attempts[0].outcome == "UNKNOWN"
    assert restored.attempts[0].finished_at is None
    assert schema["properties"]["schema_version"]["const"] == 1
    assert "ArtifactReference" in schema["$defs"]


def test_new_records_keep_strict_schema_version_and_validate_json_input() -> None:
    payload = make_task().model_dump(mode="python")
    payload["schema_version"] = True
    with pytest.raises(ValidationError):
        TaskRecord.model_validate(payload)

    intent_payload = make_intent().model_dump(mode="python")
    intent_payload["arguments_json"] = '{"nested":' + "[" * 300 + "0" + "]" * 300 + "}"
    with pytest.raises(ValidationError):
        ActionIntent.model_validate_json(json.dumps(intent_payload))
    with pytest.raises(ValidationError):
        ActionIntent.model_validate_json(b"\xff")


def test_completed_task_requires_current_validation_artifact_reference() -> None:
    artifact = make_artifact(created_at=NOW + timedelta(minutes=1))
    reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
    finished = NOW + timedelta(minutes=2)
    task = make_task(
        acceptance_criteria=("Validation output is present.",),
        state="COMPLETED",
        updated_at=finished,
        finished_at=finished,
        validation_artifact_refs=(reference,),
    )
    run = make_run(
        state="COMPLETED",
        updated_at=NOW + timedelta(minutes=1),
        finished_at=NOW + timedelta(minutes=1),
    )

    bundle = make_bundle(task=task, run=run, artifacts=(artifact,))

    assert bundle.task.state == "COMPLETED"
    assert bundle.task.validation_artifact_refs[0].scope == make_scope()
    with pytest.raises(ValidationError):
        make_task(state="COMPLETED", finished_at=finished, updated_at=finished)

    with pytest.raises(ValidationError):
        make_bundle(task=task)


def test_prior_run_task_artifact_reference_preserves_scope_without_false_local_lookup() -> None:
    prior_scope = make_scope(run_id="run.prior")
    prior_reference = ArtifactReference(artifact_id="artifact.prior", scope=prior_scope)
    task = make_task(state="RUNNING", result_artifact_refs=(prior_reference,))

    bundle = make_bundle(task=task)

    assert bundle.task.result_artifact_refs[0] == prior_reference
    assert bundle.artifacts == ()


def test_task_artifact_reference_from_another_project_or_task_is_rejected() -> None:
    for scope in (
        make_scope(project_id="project.other", run_id="run.prior"),
        make_scope(task_id="task.other", run_id="run.prior"),
    ):
        task = make_task(
            state="RUNNING",
            result_artifact_refs=(ArtifactReference(artifact_id="artifact.old", scope=scope),),
        )
        with pytest.raises(ValidationError):
            make_bundle(task=task)


def test_current_run_task_and_action_artifact_references_must_resolve() -> None:
    missing = ArtifactReference(artifact_id="artifact.missing", scope=make_scope())
    task = make_task(state="RUNNING", result_artifact_refs=(missing,))
    with pytest.raises(ValidationError):
        make_bundle(task=task)

    action = make_action(result_artifact_ids=("artifact.missing",))
    with pytest.raises(ValidationError):
        make_bundle(
            steps=(make_step(),),
            attempts=(make_attempt(),),
            actions=(action,),
        )

    artifact = make_artifact()
    resolved_action = make_action(result_artifact_ids=(artifact.artifact_id,))
    bundle = make_bundle(
        steps=(make_step(),),
        attempts=(make_attempt(),),
        actions=(resolved_action,),
        artifacts=(artifact,),
    )
    assert bundle.actions[0].result_artifact_ids == (artifact.artifact_id,)


def test_bundle_rejects_cross_scope_snapshot_and_profile_mismatches() -> None:
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(scope=make_scope(run_id="run.other")),))

    attempt = make_attempt(profile_id="profile.other")
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(),), attempts=(attempt,))
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(),), attempts=(make_attempt(agent_id="agent.other"),))

    changed_intent = make_intent(snapshot_id="snapshot.other")
    with pytest.raises(ValidationError):
        make_bundle(
            steps=(make_step(),),
            attempts=(make_attempt(),),
            actions=(make_action(intent=changed_intent),),
        )

    with pytest.raises(ValidationError):
        make_bundle(task=make_task(project_id="project.other"))
    with pytest.raises(ValidationError):
        make_bundle(task=make_task(snapshot_id="snapshot.other"))
    with pytest.raises(ValidationError):
        make_bundle(run=make_run(scope=make_scope(task_id="task.other")))
    with pytest.raises(ValidationError):
        make_bundle(run=make_run(snapshot_id="snapshot.other"))

    with pytest.raises(ValidationError):
        make_bundle(artifacts=(make_artifact(scope=make_scope(run_id="run.other")),))


def test_bundle_rejects_nested_records_outside_parent_chronology() -> None:
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(updated_at=NOW + timedelta(seconds=1)),))

    later_artifact = make_artifact(created_at=NOW + timedelta(seconds=1))
    with pytest.raises(ValidationError):
        make_bundle(artifacts=(later_artifact,))


def test_attempt_numbers_and_collection_ids_are_unique() -> None:
    duplicate_step = make_step()
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(), duplicate_step))

    second_attempt = make_attempt(attempt_id="attempt.second")
    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(),), attempts=(make_attempt(), second_attempt))

    with pytest.raises(ValidationError):
        make_bundle(steps=(make_step(),), attempts=(make_attempt(), make_attempt()))

    intent = make_intent()
    action = make_action(intent=intent)
    binding = ApprovalBinding(
        scope=intent.scope,
        action_id=intent.action_id,
        agent_id=intent.agent_id,
        snapshot_id=intent.snapshot_id,
        intent_fingerprint=intent.fingerprint,
    )
    approval = ApprovalRecord(
        approval_id="approval.fixture",
        binding=binding,
        request_actor_id="user.requester",
        requested_at=NOW,
    )
    with pytest.raises(ValidationError):
        make_bundle(
            steps=(make_step(),),
            attempts=(make_attempt(),),
            actions=(action, action),
        )
    with pytest.raises(ValidationError):
        make_bundle(
            steps=(make_step(),),
            attempts=(make_attempt(),),
            actions=(action,),
            approvals=(approval, approval),
        )
    with pytest.raises(ValidationError):
        make_bundle(artifacts=(make_artifact(), make_artifact()))


def test_terminal_records_require_ordered_finish_timestamps() -> None:
    with pytest.raises(ValidationError):
        make_task(state="FAILED")
    with pytest.raises(ValidationError):
        make_run(state="CANCELLED")
    with pytest.raises(ValidationError):
        make_step(state="COMPLETED")
    with pytest.raises(ValidationError):
        make_attempt(outcome="SUCCEEDED")

    finish_after_update = NOW + timedelta(seconds=1)
    with pytest.raises(ValidationError):
        make_task(state="CANCELLED", finished_at=finish_after_update)
    with pytest.raises(ValidationError):
        make_task(
            state="CANCELLED",
            created_at=NOW,
            updated_at=NOW,
            finished_at=NOW - timedelta(seconds=1),
        )


def test_prestart_failure_and_cancellation_do_not_fabricate_dispatch() -> None:
    failed_attempt = make_attempt(
        outcome="FAILED",
        updated_at=NOW + timedelta(seconds=1),
        finished_at=NOW + timedelta(seconds=1),
    )
    cancelled_attempt = make_attempt(
        outcome="CANCELLED",
        updated_at=NOW + timedelta(seconds=1),
        finished_at=NOW + timedelta(seconds=1),
    )
    failed_action = make_action(
        outcome="FAILED",
        updated_at=NOW + timedelta(seconds=1),
        finished_at=NOW + timedelta(seconds=1),
    )
    cancelled_action = make_action(
        outcome="CANCELLED",
        updated_at=NOW + timedelta(seconds=1),
        finished_at=NOW + timedelta(seconds=1),
    )

    assert failed_attempt.started_at is None
    assert cancelled_attempt.started_at is None
    assert failed_action.dispatched_at is None
    assert cancelled_action.dispatched_at is None

    with pytest.raises(ValidationError):
        make_attempt(
            outcome="UNKNOWN",
            updated_at=NOW,
            finished_at=NOW - timedelta(seconds=1),
        )
    with pytest.raises(ValidationError):
        make_action(
            outcome="UNKNOWN",
            updated_at=NOW,
            finished_at=NOW - timedelta(seconds=1),
        )


def test_action_arguments_normalize_order_whitespace_and_unicode_for_fingerprint() -> None:
    left = make_intent(arguments_json=' { "z" : "\u03c0", "a": 1 } ')
    right = make_intent(arguments_json='{"a":1,"z":"\u03c0"}')

    assert left.arguments_json == '{"a":1,"z":"\\u03c0"}'
    assert left.fingerprint == right.fingerprint
    assert len(left.fingerprint) == 64


def test_supported_decimal_and_exponent_values_keep_their_numeric_value() -> None:
    intent = make_intent(arguments_json='{"amount":1.25,"ratio":0.1,"scale":1e2}')

    assert intent.arguments_json == '{"amount":1.25,"ratio":0.1,"scale":100.0}'


@pytest.mark.parametrize(
    "arguments",
    (
        '{"outer":{"x":1,"x":2}}',
        "[]",
        "null",
        "NaN",
        '{"x":Infinity}',
        '{"x":1e10000}',
        '{"x":9007199254740993.0}',
        '{"x":1.0000000000000001}',
        '{"x":1e-999}',
        '{"x":"\\ud800"}',
        '{"x":' + "[" * 300 + "0" + "]" * 300 + "}",
    ),
)
def test_invalid_ambiguous_or_deep_argument_json_fails_as_validation_error(
    arguments: str,
) -> None:
    with pytest.raises(ValidationError):
        make_intent(arguments_json=arguments)

    with pytest.raises(ValidationError):
        make_intent(arguments_json={"not": "a serialized JSON object"})


def test_intent_fingerprint_covers_target_and_rejects_caller_digest() -> None:
    intent = make_intent()

    assert intent.fingerprint != make_intent(target="fixture:other").fingerprint
    assert intent.fingerprint != make_intent(arguments_json='{"changed":true}').fingerprint
    assert intent.fingerprint != make_intent(scope=make_scope(run_id="run.other")).fingerprint
    assert intent.fingerprint != make_intent(snapshot_id="snapshot.other").fingerprint
    with pytest.raises(ValidationError):
        make_intent(fingerprint="0" * 64)


def test_approval_binding_matches_exact_intent_and_stale_binding_is_rejected() -> None:
    intent = make_intent()
    binding = ApprovalBinding(
        scope=intent.scope,
        action_id=intent.action_id,
        agent_id=intent.agent_id,
        snapshot_id=intent.snapshot_id,
        intent_fingerprint=intent.fingerprint,
    )
    approval = ApprovalRecord(
        approval_id="approval.fixture",
        binding=binding,
        request_actor_id="user.requester",
        requested_at=NOW,
        decision="APPROVED",
        decision_actor_id="user.approver",
        decided_at=NOW + timedelta(seconds=1),
        expires_at=NOW + timedelta(hours=1),
    )
    action = make_action(intent=intent)
    bundle = make_bundle(
        steps=(make_step(),),
        attempts=(make_attempt(),),
        actions=(action,),
        approvals=(approval,),
    )

    assert bundle.approvals[0].binding.intent_fingerprint == intent.fingerprint

    changed_action = make_action(intent=make_intent(arguments_json='{"a":2}'))
    with pytest.raises(ValidationError):
        make_bundle(
            steps=(make_step(),),
            attempts=(make_attempt(),),
            actions=(changed_action,),
            approvals=(approval,),
        )


def test_approval_state_metadata_and_chronology_are_validated() -> None:
    binding = ApprovalBinding(
        scope=make_scope(),
        action_id="action.fixture",
        agent_id=AGENT_ID,
        snapshot_id=SNAPSHOT_ID,
        intent_fingerprint=make_intent().fingerprint,
    )
    common = {
        "approval_id": "approval.fixture",
        "binding": binding,
        "request_actor_id": "user.requester",
        "requested_at": NOW,
    }
    with pytest.raises(ValidationError):
        ApprovalRecord.model_validate({**common, "decision_actor_id": "user.approver"})

    with pytest.raises(ValidationError):
        ApprovalRecord.model_validate(
            {
                **common,
                "decision": "APPROVED",
                "decision_actor_id": "user.approver",
                "decided_at": NOW + timedelta(minutes=1),
                "expires_at": NOW,
            }
        )

    with pytest.raises(ValidationError):
        ApprovalRecord.model_validate(
            {
                **common,
                "decision": "APPROVED",
                "decision_actor_id": "user.approver",
                "decided_at": NOW + timedelta(minutes=1),
            }
        )

    revoked = ApprovalRecord.model_validate(
        {
            **common,
            "decision": "REVOKED",
            "decision_actor_id": "user.approver",
            "decided_at": NOW + timedelta(minutes=1),
            "expires_at": NOW + timedelta(hours=1),
            "revoked_by_actor_id": "user.revoker",
            "revoked_at": NOW + timedelta(minutes=2),
        }
    )
    assert revoked.decision == "REVOKED"
    assert revoked.decision_actor_id == "user.approver"

    with pytest.raises(ValidationError):
        ApprovalRecord.model_validate(
            {
                **common,
                "decision": "REVOKED",
                "decision_actor_id": "user.approver",
                "decided_at": NOW + timedelta(minutes=2),
                "revoked_by_actor_id": "user.revoker",
                "revoked_at": NOW + timedelta(minutes=1),
            }
        )


def test_unknown_action_and_attempt_preserve_ambiguous_finish_state() -> None:
    attempt = make_attempt(
        outcome="UNKNOWN",
        started_at=NOW,
        updated_at=NOW + timedelta(minutes=1),
    )
    action = make_action(
        outcome="UNKNOWN",
        updated_at=NOW + timedelta(minutes=1),
    )
    bundle = make_bundle(
        task=make_task(state="RUNNING", updated_at=NOW + timedelta(minutes=1)),
        run=make_run(state="RUNNING", updated_at=NOW + timedelta(minutes=1)),
        steps=(make_step(state="RUNNING", updated_at=NOW + timedelta(minutes=1)),),
        attempts=(attempt,),
        actions=(action,),
    )

    assert bundle.attempts[0].outcome == "UNKNOWN"
    assert bundle.attempts[0].finished_at is None
    assert bundle.actions[0].outcome == "UNKNOWN"
    assert bundle.actions[0].finished_at is None


def test_attempt_and_artifact_numeric_fields_are_strict() -> None:
    with pytest.raises(ValidationError):
        make_attempt(attempt_number=True)
    with pytest.raises(ValidationError):
        make_attempt(attempt_number=1.0)
    with pytest.raises(ValidationError):
        make_artifact(byte_count=True)
    with pytest.raises(ValidationError):
        make_artifact(byte_count=1.0)


def test_input_lists_are_detached_and_nested_records_are_immutable() -> None:
    steps = [make_step()]
    bundle = make_bundle(steps=steps)
    steps.append(make_step(step_id="step.later"))

    assert len(bundle.steps) == 1
    with pytest.raises(ValidationError):
        setattr(bundle.task, "goal", "mutated")


def test_snapshot_fixture_is_test_only_and_not_a_product_role() -> None:
    snapshot = make_snapshot()

    assert snapshot.roles[0].name.startswith("Test-only")
    assert snapshot.agents[0].name.startswith("Test-only")
