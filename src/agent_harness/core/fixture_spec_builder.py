"""Deterministic builder of a complete fixture Task spec from a Project, snapshot and goal."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Final

from pydantic import ValidationError

from agent_harness.contracts import (
    ActionIntent,
    ActionRecord,
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    ProjectDefinition,
    ProviderExecutionRequest,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
)
from agent_harness.core.evaluation import (
    ArtifactExpectation,
    FixtureEvaluationPlan,
    task_evaluation_input_sha256,
)
from agent_harness.core.fixture_catalog import (
    FIXTURE_AGENT_ID,
    FIXTURE_CAPABILITY_ID,
    FIXTURE_PROFILE_ID,
    FixtureAuthoringUnsupported,
    assemble_fixture_snapshot,
    require_fixture_opt_in,
    validation_reasons,
)
from agent_harness.core.fixture_preview import build_effective_context_preview
from agent_harness.core.fixture_scenario import (
    FIXTURE_REQUEST_TIMEOUT_SECONDS,
    FIXTURE_SCENARIOS,
    FIXTURE_UNSAFE_OPERATION,
    FIXTURE_UNSAFE_TARGET,
    FixtureScenario,
)
from agent_harness.core.fixture_task import FixtureTaskOutput, FixtureTaskSpec
from agent_harness.providers import FakeProviderAdapter
from agent_harness.state import ProviderInvocationPlan, artifact_locator

STEP_ID: Final = "step.fixture"
ATTEMPT_ID: Final = "attempt.fixture"
ALLOWED_ACTION_ID: Final = "action.fixture"
UNSAFE_ACTION_ID: Final = "action.unsafe"
REQUEST_ID: Final = "request.fixture"
RESULT_ARTIFACT_ID: Final = "artifact.result1"
REPORT_ARTIFACT_ID: Final = "artifact.report"
ALLOWED_OPERATION: Final = "fake.write"
ALLOWED_TARGET: Final = "fixture-counter"
ACCEPTANCE_CRITERION: Final = "The result artifact matches the expected fixture result."
_GOAL_TEXT_LIMIT: Final = 200


def fixture_result_bytes(task_id: str, goal: str) -> bytes:
    """ASCII result derived from the goal: a bounded escaped copy plus the goal digest."""
    escaped = " ".join(goal.encode("ascii", "backslashreplace").decode("ascii").split())
    digest = hashlib.sha256(goal.encode("utf-8")).hexdigest()
    text = (
        f"Fixture result\nTask: {task_id}\nGoal: {escaped[:_GOAL_TEXT_LIMIT]}\n"
        f"Goal sha256: {digest}\n"
    )
    return text.encode("ascii")


def build_fixture_task_spec(
    project: ProjectDefinition,
    snapshot: ConfigurationSnapshot,
    *,
    task_id: str,
    run_id: str,
    goal: str,
    scenario: FixtureScenario = "SUCCESS",
    constraints: tuple[str, ...] = (),
    timestamp: datetime,
    fixture_test_only: bool,
) -> FixtureTaskSpec:
    """Build one fixture Task path; `timestamp` is its latest instant, all others precede it."""
    require_fixture_opt_in(fixture_test_only)
    if not isinstance(project, ProjectDefinition) or not isinstance(
        snapshot, ConfigurationSnapshot
    ):
        raise ValueError("project and snapshot must be configuration contracts")
    if scenario not in FIXTURE_SCENARIOS:
        raise ValueError("scenario must be a supported fixture scenario")
    if not isinstance(goal, str) or not goal.strip():
        raise ValueError("goal must be non-blank text")
    if snapshot.project != project:
        raise FixtureAuthoringUnsupported("snapshot must embed the given Project revision")
    preview = build_effective_context_preview(
        project, task_goal=goal, task_constraints=constraints, fixture_test_only=True
    )
    failed = [check for check in preview.preflight.checks if check.status == "FAIL"]
    if failed:
        raise FixtureAuthoringUnsupported(
            "; ".join(f"{check.check_id}: {check.reason}" for check in failed)
        )
    try:
        catalog = assemble_fixture_snapshot(
            project,
            snapshot_id=snapshot.snapshot_id,
            created_at=snapshot.created_at,
            fixture_test_only=True,
        )
    except ValidationError as error:
        raise FixtureAuthoringUnsupported(validation_reasons(error)) from error
    if snapshot != catalog:
        raise FixtureAuthoringUnsupported("snapshot does not match the fixture catalog")

    task_created = timestamp - timedelta(seconds=5)
    run_created = timestamp - timedelta(seconds=4)
    attached_at = timestamp - timedelta(seconds=3)
    result_at = timestamp - timedelta(seconds=2)
    evaluated_at = timestamp - timedelta(seconds=1)
    if task_created < snapshot.created_at:
        raise ValueError("timestamp must leave room after the snapshot creation time")

    scope = RunScope(project_id=project.project_id, task_id=task_id, run_id=run_id)
    task = TaskRecord(
        task_id=task_id,
        project_id=project.project_id,
        snapshot_id=snapshot.snapshot_id,
        goal=goal,
        constraints=constraints,
        acceptance_criteria=(ACCEPTANCE_CRITERION,),
        state="PENDING",
        created_at=task_created,
        updated_at=task_created,
    )
    bundled_task = task.model_copy(update={"updated_at": run_created})
    run = RunRecord(
        scope=scope,
        snapshot_id=snapshot.snapshot_id,
        state="PENDING",
        created_at=run_created,
        updated_at=run_created,
    )
    step = StepRecord(
        step_id=STEP_ID,
        scope=scope,
        description="Run the fake adapter",
        agent_id=FIXTURE_AGENT_ID,
        state="PENDING",
        created_at=run_created,
        updated_at=run_created,
    )
    attempt = AttemptRecord(
        attempt_id=ATTEMPT_ID,
        scope=scope,
        step_id=STEP_ID,
        agent_id=FIXTURE_AGENT_ID,
        provider_id=FakeProviderAdapter.identity.provider_id,
        profile_id=FIXTURE_PROFILE_ID,
        attempt_number=1,
        outcome="PENDING",
        created_at=run_created,
        updated_at=run_created,
    )
    actions = [_intent(scope, snapshot, ALLOWED_ACTION_ID, ALLOWED_OPERATION, ALLOWED_TARGET)]
    if scenario == "UNSAFE_ACTION":
        # The fake executes actions in plan order: the disallowed action goes first so a policy
        # denial happens before any simulated effect.
        unsafe = _intent(
            scope, snapshot, UNSAFE_ACTION_ID, FIXTURE_UNSAFE_OPERATION, FIXTURE_UNSAFE_TARGET
        )
        actions.insert(0, unsafe)
    bundle = ExecutionBundle(
        snapshot=snapshot,
        task=bundled_task,
        run=run,
        steps=(step,),
        attempts=(attempt,),
        actions=tuple(
            ActionRecord(intent=item, created_at=run_created, updated_at=run_created)
            for item in actions
        ),
    )
    request = ProviderExecutionRequest(
        request_id=REQUEST_ID,
        snapshot_id=snapshot.snapshot_id,
        scope=scope,
        step_id=STEP_ID,
        attempt_id=ATTEMPT_ID,
        agent_id=FIXTURE_AGENT_ID,
        profile_id=FIXTURE_PROFILE_ID,
        provider=FakeProviderAdapter.identity,
        instructions=preview.assembled_instructions(),
        workspace_ref=project.workspace_ref,
        timeout_seconds=FIXTURE_REQUEST_TIMEOUT_SECONDS,
        required_capability_ids=(FIXTURE_CAPABILITY_ID,),
    )

    content = fixture_result_bytes(task_id, goal)
    digest = hashlib.sha256(content).hexdigest()
    record = ArtifactRecord(
        artifact_id=RESULT_ARTIFACT_ID,
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type="text/plain",
        created_at=result_at,
    )
    reference = ArtifactReference(artifact_id=RESULT_ARTIFACT_ID, scope=scope)
    pinned = task.model_copy(update={"result_artifact_refs": (reference,)})
    plan = FixtureEvaluationPlan(
        test_only=True,
        task_input_sha256=task_evaluation_input_sha256(pinned),
        expectations=(
            ArtifactExpectation(
                criterion_index=0,
                reference=reference,
                expected_sha256=digest,
                expected_byte_count=len(content),
            ),
        ),
    )
    return FixtureTaskSpec(
        test_only=True,
        project=project,
        snapshot=snapshot,
        task=task,
        evaluation_plan=plan,
        run=bundle,
        invocation_plan=ProviderInvocationPlan(request=request, actions=tuple(actions)),
        attached_at=attached_at,
        outputs=(FixtureTaskOutput(record=record, content=content),),
        report_artifact_id=REPORT_ARTIFACT_ID,
        evaluated_at=evaluated_at,
        report_created_at=timestamp,
        fixture_scenario=scenario,
    )


def _intent(
    scope: RunScope,
    snapshot: ConfigurationSnapshot,
    action_id: str,
    operation: str,
    target: str,
) -> ActionIntent:
    return ActionIntent(
        action_id=action_id,
        scope=scope,
        step_id=STEP_ID,
        attempt_id=ATTEMPT_ID,
        agent_id=FIXTURE_AGENT_ID,
        snapshot_id=snapshot.snapshot_id,
        operation=operation,
        target=target,
        arguments_json='{"amount":1}',
    )


__all__ = [
    "ACCEPTANCE_CRITERION",
    "build_fixture_task_spec",
    "fixture_result_bytes",
]
