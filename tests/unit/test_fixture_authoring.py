"""Fixture authoring core: catalog, snapshot, preview, scenario field, action predicate, builder."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fixture_task_specs import LedgerAdapter, make_spec, new_state, run_spec, summarize

from agent_harness.contracts import (
    AgentInstructionOverride,
    ConfigurationSnapshot,
    FixtureSubmissionRequest,
    ProjectDefinition,
    RoleInstructionOverride,
)
from agent_harness.control_plane.fixture_submissions import (
    FixtureSubmissionService,
    FixtureSubmissionServiceInvalidInput,
)
from agent_harness.core import FixtureTaskSpec
from agent_harness.core.fixture_catalog import (
    FIXTURE_AGENT_ID,
    FIXTURE_CAPABILITY_ID,
    FIXTURE_PROFILE_ID,
    FIXTURE_ROLE_ID,
    FixtureAuthoringUnsupported,
    build_fixture_snapshot,
    fixture_agent,
    fixture_global_instructions,
    fixture_profile,
    fixture_role,
    fixture_supported_capability_ids,
)
from agent_harness.core.fixture_preview import (
    ENFORCEMENT_NOTICE,
    ORDERING_NOTICE,
    build_effective_context_preview,
    run_fixture_preflight,
)
from agent_harness.core.fixture_scenario import (
    FIXTURE_ACTION_DENIED_REASON,
    FIXTURE_HOLD_SECONDS,
    FIXTURE_REQUEST_TIMEOUT_SECONDS,
    FIXTURE_SCENARIOS,
    FIXTURE_UNSAFE_OPERATION,
    FIXTURE_UNSAFE_TARGET,
    is_fixture_action_allowed,
)
from agent_harness.core.fixture_spec_builder import (
    ALLOWED_OPERATION,
    ALLOWED_TARGET,
    build_fixture_task_spec,
    fixture_result_bytes,
)
from agent_harness.providers import ActionPolicyDecision
from agent_harness.state import SQLiteConfigurationStore

STAMP = datetime(2026, 3, 1, 12, tzinfo=UTC)
SNAPSHOT_AT = STAMP - timedelta(hours=1)

# Captured from tests/unit/fixture_task_specs.make_spec before FixtureTaskSpec gained the
# fixture_scenario field; a default spec must keep serializing to exactly these values.
LEGACY_DEFAULT = {
    1: (
        "e7f90989c20b14517def6213da25dcb8ac66f4d1b6aeebe784d2e54db2f79d99",
        8127,
        "34011f4fde4b124d341140ae4d4171671db7d622a17183b832f3b557940b6232",
    ),
    2: (
        "2ea8f8f554a5a13f4384cea2ae94eb6e8bb723de119d234b55b0dfbffcf179b6",
        9008,
        "494ee8612d45e9dda5c8b815664c2566ddee92fc0bf77c6ac31180d036c042d0",
    ),
}


def canonical(spec: FixtureTaskSpec) -> str:
    return json.dumps(
        spec.model_dump(mode="json", warnings=False),
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def fixture_project(project_id: str = "project.alpha", **changes: Any) -> ProjectDefinition:
    values: dict[str, Any] = {
        "project_id": project_id,
        "config_revision": 1,
        "name": "Alpha",
        "workspace_ref": "workspace-alpha",
        "project_type": "test",
        "enabled_role_ids": (FIXTURE_ROLE_ID,),
        "enabled_agent_ids": (FIXTURE_AGENT_ID,),
    }
    values.update(changes)
    return ProjectDefinition.model_validate(values)


def snapshot_for(project: ProjectDefinition, snapshot_id: str = "snapshot.alpha") -> Any:
    return build_fixture_snapshot(
        project, snapshot_id=snapshot_id, created_at=SNAPSHOT_AT, fixture_test_only=True
    )


def build(project: ProjectDefinition | None = None, **changes: Any) -> FixtureTaskSpec:
    project = fixture_project() if project is None else project
    values: dict[str, Any] = {
        "task_id": "task.alpha",
        "run_id": "run.alpha",
        "goal": "Write the fixture result.",
        "timestamp": STAMP,
        "fixture_test_only": True,
    }
    values.update(changes)
    return build_fixture_task_spec(project, snapshot_for(project), **values)


def submission_root(tmp_path: Path) -> Path:
    root = tmp_path / "submissions"
    root.mkdir()
    root.chmod(0o700)
    return root


def request_for(spec: FixtureTaskSpec, spec_json: str | None = None) -> FixtureSubmissionRequest:
    text = canonical(spec) if spec_json is None else spec_json
    return FixtureSubmissionRequest(
        test_only=True,
        submission_id="submission.alpha",
        runtime_id="runtime.authoring",
        actor_ref="actor.authoring",
        requested_at=STAMP,
        scope=spec.scope,
        spec_json=text,
        spec_sha256=hashlib.sha256(text.encode("ascii")).hexdigest(),
    )


async def predicate_authorizer(intent: Any) -> ActionPolicyDecision:
    allowed = is_fixture_action_allowed(intent.operation, intent.target, fixture_test_only=True)
    return ActionPolicyDecision(
        allowed=allowed, reason="fixture action policy" if allowed else FIXTURE_ACTION_DENIED_REASON
    )


# ---------------------------------------------------------------------------
# Scenario field: byte-identical default serialization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("outputs", [1, 2])
def test_default_spec_serializes_exactly_as_before_the_scenario_field(outputs: int) -> None:
    digest, canonical_size, plain_json_sha = LEGACY_DEFAULT[outputs]
    spec = make_spec(outputs=outputs)

    assert spec.fixture_scenario == "SUCCESS"
    assert spec.digest == digest
    assert hashlib.sha256(canonical(spec).encode("ascii")).hexdigest() == digest
    assert len(canonical(spec)) == canonical_size
    assert hashlib.sha256(spec.model_dump_json().encode()).hexdigest() == plain_json_sha
    assert "fixture_scenario" not in canonical(spec)
    assert "fixture_scenario" not in spec.model_dump(mode="python")
    again = FixtureTaskSpec.model_validate_json(spec.model_dump_json())
    assert again == spec and again.digest == digest


def test_non_default_scenario_is_serialized_and_changes_identity() -> None:
    base = make_spec()
    for scenario in FIXTURE_SCENARIOS:
        spec = FixtureTaskSpec.model_validate(
            {**base.model_dump(mode="python"), "fixture_scenario": scenario}
        )
        assert spec.fixture_scenario == scenario
        round_trip = FixtureTaskSpec.model_validate_json(spec.model_dump_json())
        assert round_trip == spec and round_trip.digest == spec.digest
        if scenario == "SUCCESS":
            assert spec.digest == base.digest and "fixture_scenario" not in canonical(spec)
        else:
            assert f'"fixture_scenario":"{scenario}"' in canonical(spec)
            assert spec.digest != base.digest


def test_unknown_scenario_is_refused() -> None:
    base = make_spec()
    with pytest.raises(ValueError):
        FixtureTaskSpec.model_validate({**base.model_dump(mode="python"), "fixture_scenario": "X"})


def test_facade_refuses_an_explicit_default_scenario_as_non_canonical(tmp_path: Path) -> None:
    spec = build()
    values = json.loads(canonical(spec))
    values["fixture_scenario"] = "SUCCESS"
    text = json.dumps(
        values, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True
    )
    store = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    store.save_project_revision(spec.project, None)
    store.save_snapshot(spec.snapshot)
    root = submission_root(tmp_path)
    service = FixtureSubmissionService(root, "runtime.authoring", store)

    with pytest.raises(FixtureSubmissionServiceInvalidInput):
        service.submit(request_for(spec, text))


# ---------------------------------------------------------------------------
# Opt-in
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", [False, 1, "yes", None])
def test_every_public_entry_point_requires_the_strict_opt_in(flag: Any) -> None:
    project = fixture_project()
    snapshot = snapshot_for(project)
    calls: list[Callable[[], object]] = [
        lambda: fixture_global_instructions(fixture_test_only=flag),
        lambda: fixture_role(fixture_test_only=flag),
        lambda: fixture_agent(fixture_test_only=flag),
        lambda: fixture_profile(fixture_test_only=flag),
        lambda: fixture_supported_capability_ids(fixture_test_only=flag),
        lambda: build_fixture_snapshot(
            project, snapshot_id="snapshot.alpha", created_at=SNAPSHOT_AT, fixture_test_only=flag
        ),
        lambda: build_effective_context_preview(project, fixture_test_only=flag),
        lambda: run_fixture_preflight(project, fixture_test_only=flag),
        lambda: is_fixture_action_allowed(
            ALLOWED_OPERATION, ALLOWED_TARGET, fixture_test_only=flag
        ),
        lambda: build_fixture_task_spec(
            project,
            snapshot,
            task_id="task.alpha",
            run_id="run.alpha",
            goal="Goal.",
            timestamp=STAMP,
            fixture_test_only=flag,
        ),
    ]
    for call in calls:
        with pytest.raises(ValueError, match="fixture_test_only=True"):
            call()


def test_opt_in_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        fixture_role(True)  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Catalog and snapshot
# ---------------------------------------------------------------------------


def test_catalog_is_test_only_provider_fake_and_credential_free() -> None:
    role = fixture_role(fixture_test_only=True)
    agent = fixture_agent(fixture_test_only=True)
    profile = fixture_profile(fixture_test_only=True)
    glob = fixture_global_instructions(fixture_test_only=True)

    assert "test-only" in role.name and "not a product Role" in role.name
    assert "test-only" in role.base_instructions.lower() and "test-only" in glob.text.lower()
    assert "test-only" in agent.name
    assert profile.credential_ref is None and profile.shared_quota_id is None
    assert profile.provider_id == agent.provider_id == "provider.fake"
    assert agent.role_id == role.role_id and agent.role_revision == role.revision
    assert agent.profile_id == profile.profile_id == FIXTURE_PROFILE_ID
    assert FIXTURE_CAPABILITY_ID in fixture_supported_capability_ids(fixture_test_only=True)


def test_snapshot_builder_pins_exactly_the_fixture_catalog() -> None:
    project = fixture_project(instructions="Project text")
    snapshot = snapshot_for(project)

    assert ConfigurationSnapshot.model_validate_json(snapshot.model_dump_json()) == snapshot
    assert snapshot.project == project
    assert [role.role_id for role in snapshot.roles] == [FIXTURE_ROLE_ID]
    assert [agent.agent_id for agent in snapshot.agents] == [FIXTURE_AGENT_ID]
    assert [profile.profile_id for profile in snapshot.profiles] == [FIXTURE_PROFILE_ID]
    assert snapshot.extension_pins == ()
    assert 'credential_ref":null' in snapshot.model_dump_json().replace(" ", "")


@pytest.mark.parametrize(
    "changes",
    [
        {"enabled_plugin_ids": ("plugin.one",)},
        {"enabled_mcp_server_ids": ("mcp.one",)},
        {"enabled_skill_ids": ("skill.one",)},
        {"enabled_role_ids": (FIXTURE_ROLE_ID, "role.other")},
        {"enabled_role_ids": ()},
        {"enabled_agent_ids": ("agent.other",)},
        {"enabled_agent_ids": ()},
        {
            "role_instruction_overrides": (
                RoleInstructionOverride(role_id="role.other", instructions="x"),
            )
        },
    ],
)
def test_snapshot_builder_refuses_unsupported_configuration(changes: dict[str, Any]) -> None:
    with pytest.raises(FixtureAuthoringUnsupported):
        snapshot_for(fixture_project(**changes))


# ---------------------------------------------------------------------------
# Effective-context preview and preflight
# ---------------------------------------------------------------------------

LAYER_IDS = (
    "FIXED_POLICY",
    "GLOBAL",
    "ROLE_BASE",
    "PROJECT",
    "PROJECT_ROLE",
    "AGENT",
    "TASK",
)


def test_preview_lists_seven_layers_in_order_with_sources_and_empty_marks() -> None:
    project = fixture_project(config_revision=4, instructions="Project wide text")
    preview = build_effective_context_preview(
        project,
        task_goal="Do the thing.",
        task_constraints=("No network.",),
        fixture_test_only=True,
    )
    layers = {layer.layer_id: layer for layer in preview.layers}

    assert tuple(layer.layer_id for layer in preview.layers) == LAYER_IDS
    assert [layer.position for layer in preview.layers] == [1, 2, 3, 4, 5, 6, 7]
    assert "fixture action policy" in layers["FIXED_POLICY"].text.lower()
    assert layers["FIXED_POLICY"].source_revision is None
    assert layers["GLOBAL"].text == fixture_global_instructions(fixture_test_only=True).text
    assert layers["GLOBAL"].source_revision == 1
    assert layers["ROLE_BASE"].text == fixture_role(fixture_test_only=True).base_instructions
    assert FIXTURE_ROLE_ID in layers["ROLE_BASE"].source
    assert layers["PROJECT"].text == "Project wide text"
    assert layers["PROJECT"].source_revision == 4
    assert layers["TASK"].text == "Do the thing.\nConstraints:\n- No network."
    assert [layer.layer_id for layer in preview.layers if layer.empty] == [
        "PROJECT_ROLE",
        "AGENT",
    ]
    assert preview.project_id == "project.alpha" and preview.config_revision == 4
    assert preview.preflight.passed


def test_empty_project_and_task_layers_are_marked_empty() -> None:
    preview = build_effective_context_preview(fixture_project(), fixture_test_only=True)

    assert [layer.layer_id for layer in preview.layers if layer.empty] == [
        "PROJECT",
        "PROJECT_ROLE",
        "AGENT",
        "TASK",
    ]
    assembled = preview.assembled_instructions()
    assert "[Project instructions]" not in assembled and "[Global Harness" in assembled


def test_project_role_and_agent_overrides_fill_their_layers() -> None:
    project = fixture_project(
        role_instruction_overrides=(
            RoleInstructionOverride(role_id=FIXTURE_ROLE_ID, instructions="Role override"),
        ),
        agent_instruction_overrides=(
            AgentInstructionOverride(agent_id=FIXTURE_AGENT_ID, instructions="Agent override"),
        ),
    )
    layers = {
        layer.layer_id: layer
        for layer in build_effective_context_preview(project, fixture_test_only=True).layers
    }

    assert layers["PROJECT_ROLE"].text == "Role override" and not layers["PROJECT_ROLE"].empty
    assert FIXTURE_ROLE_ID in layers["PROJECT_ROLE"].source
    assert layers["AGENT"].text == "Agent override" and not layers["AGENT"].empty
    assert "override" in layers["AGENT"].source


def test_preview_states_the_disclaimers_and_never_holds_a_credential() -> None:
    project = fixture_project(
        instructions="Project text",
        role_instruction_overrides=(
            RoleInstructionOverride(role_id=FIXTURE_ROLE_ID, instructions="Role override"),
        ),
    )
    preview = build_effective_context_preview(
        project, task_goal="Goal", task_constraints=("c",), fixture_test_only=True
    )
    serialized = preview.model_dump_json().lower()

    assert preview.ordering_notice == ORDERING_NOTICE
    assert "not precedence" in preview.ordering_notice
    assert preview.enforcement_notice == ENFORCEMENT_NOTICE
    assert "machine-enforced" in preview.enforcement_notice
    assert "credential" not in serialized and "secret" not in serialized
    assert FIXTURE_UNSAFE_TARGET not in serialized
    assert "fake.write" in preview.layers[0].text
    assert type(preview).model_config["frozen"] is True


def test_preflight_passes_for_the_fixture_configuration() -> None:
    preflight = run_fixture_preflight(fixture_project(), fixture_test_only=True)

    assert preflight.passed
    assert [check.check_id for check in preflight.checks] == [
        "REFERENCE_VALIDATION",
        "FIXTURE_ROLE_AGENT_ENABLED",
        "PROVIDER_IS_OFFLINE_FAKE",
        "REQUIRED_CAPABILITIES_SUPPORTED",
        "UNSUPPORTED_CATALOGS_ABSENT",
    ]
    assert all(check.status == "PASS" and check.reason for check in preflight.checks)


@pytest.mark.parametrize(
    ("changes", "failing"),
    [
        (
            {"enabled_plugin_ids": ("plugin.one",)},
            {"REFERENCE_VALIDATION", "UNSUPPORTED_CATALOGS_ABSENT"},
        ),
        (
            {"enabled_mcp_server_ids": ("mcp.one",)},
            {"REFERENCE_VALIDATION", "UNSUPPORTED_CATALOGS_ABSENT"},
        ),
        (
            {"enabled_skill_ids": ("skill.one",)},
            {"REFERENCE_VALIDATION", "UNSUPPORTED_CATALOGS_ABSENT"},
        ),
        (
            {"enabled_role_ids": (FIXTURE_ROLE_ID, "role.product")},
            {"REFERENCE_VALIDATION", "FIXTURE_ROLE_AGENT_ENABLED"},
        ),
        (
            {"enabled_agent_ids": ("agent.product",)},
            {"REFERENCE_VALIDATION", "FIXTURE_ROLE_AGENT_ENABLED", "PROVIDER_IS_OFFLINE_FAKE"},
        ),
        (
            {"enabled_role_ids": (), "enabled_agent_ids": ()},
            {"REFERENCE_VALIDATION", "FIXTURE_ROLE_AGENT_ENABLED"},
        ),
    ],
)
def test_preflight_fails_with_reasons_for_unsupported_configuration(
    changes: dict[str, Any], failing: set[str]
) -> None:
    preview = build_effective_context_preview(
        fixture_project(**changes), task_goal="Goal", fixture_test_only=True
    )

    assert not preview.preflight.passed
    failed = {check.check_id for check in preview.preflight.checks if check.status == "FAIL"}
    assert failed == failing
    assert all(check.reason.strip() for check in preview.preflight.checks)
    assert len(preview.layers) == 7


def test_preflight_names_the_offending_identifiers() -> None:
    preflight = run_fixture_preflight(
        fixture_project(enabled_plugin_ids=("plugin.one",), enabled_agent_ids=("agent.product",)),
        fixture_test_only=True,
    )
    reasons = {check.check_id: check.reason for check in preflight.checks}

    assert "plugin.one" in reasons["UNSUPPORTED_CATALOGS_ABSENT"]
    assert "agent.product" in reasons["FIXTURE_ROLE_AGENT_ENABLED"]
    assert "agent.product" in reasons["PROVIDER_IS_OFFLINE_FAKE"]


# ---------------------------------------------------------------------------
# Fixed action predicate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "target", "allowed"),
    [
        ("fake.write", "fixture-counter", True),
        ("fake.read", "fixture-counter", True),
        ("fake.write", "fixture-a-b-2", True),
        (FIXTURE_UNSAFE_OPERATION, FIXTURE_UNSAFE_TARGET, False),
        ("fake.write", FIXTURE_UNSAFE_TARGET, False),
        (FIXTURE_UNSAFE_OPERATION, "fixture-counter", False),
        ("fake.delete", "fixture-counter", False),
        ("fake.write", "counter", False),
        ("fake.write", "fixture-", False),
        ("fake.write", "Fixture-counter", False),
        ("fake.write", "fixture-counter/../x", False),
        ("fake.write", "", False),
        ("", "fixture-counter", False),
    ],
)
def test_action_predicate_is_a_fixed_allowlist(operation: str, target: str, allowed: bool) -> None:
    assert is_fixture_action_allowed(operation, target, fixture_test_only=True) is allowed


def test_predicate_allows_the_planned_actions_of_the_existing_test_builder() -> None:
    for outputs in (1, 2):
        actions = make_spec(outputs=outputs).invocation_plan.actions
        assert [(a.operation, a.target) for a in actions] == [("fake.write", "fixture-counter")]
        assert all(
            is_fixture_action_allowed(a.operation, a.target, fixture_test_only=True)
            for a in actions
        )


# ---------------------------------------------------------------------------
# Spec builder
# ---------------------------------------------------------------------------


def test_builder_output_is_deterministic_and_validates() -> None:
    first = build()
    second = build()

    assert first == second and first.digest == second.digest
    assert FixtureTaskSpec.model_validate_json(first.model_dump_json()) == first
    assert first.fixture_scenario == "SUCCESS"
    assert "fixture_scenario" not in canonical(first)
    assert len(first.run.steps) == 1 and len(first.run.attempts) == 1
    assert [(a.operation, a.target) for a in first.invocation_plan.actions] == [
        (ALLOWED_OPERATION, ALLOWED_TARGET)
    ]
    assert first.task.goal == "Write the fixture result."
    assert first.report_created_at == STAMP
    assert max(
        first.attached_at, first.evaluated_at, first.outputs[0].record.created_at
    ) < first.report_created_at + timedelta(seconds=1)
    assert first.invocation_plan.request.timeout_seconds == FIXTURE_REQUEST_TIMEOUT_SECONDS
    assert FIXTURE_REQUEST_TIMEOUT_SECONDS >= 2 * FIXTURE_HOLD_SECONDS
    assert FIXTURE_HOLD_SECONDS == 15


def test_result_output_is_ascii_and_derived_from_the_goal() -> None:
    one = build(goal="First goal")
    two = build(goal="Second goal")
    unicode_spec = build(goal="Caf\u00e9 \u2014 goal\nwith lines")
    content = unicode_spec.outputs[0].content

    assert one.outputs[0].content != two.outputs[0].content
    assert content.decode("ascii").startswith("Fixture result\nTask: task.alpha\n")
    assert "\\xe9" in content.decode("ascii") and "\\u2014" in content.decode("ascii")
    assert content == fixture_result_bytes("task.alpha", "Caf\u00e9 \u2014 goal\nwith lines")
    assert len(build(goal="x" * 5000).outputs[0].content) < 600
    assert (
        one.evaluation_plan.expectations[0].expected_sha256
        == hashlib.sha256(one.outputs[0].content).hexdigest()
    )


def test_request_instructions_are_the_previewed_context() -> None:
    project = fixture_project(instructions="Project wide text")
    spec = build(project, goal="Goal text", constraints=("Be brief.",))
    preview = build_effective_context_preview(
        project, task_goal="Goal text", task_constraints=("Be brief.",), fixture_test_only=True
    )

    assert spec.invocation_plan.request.instructions == preview.assembled_instructions()
    assert "Project wide text" in spec.invocation_plan.request.instructions
    assert spec.task.constraints == ("Be brief.",)


def test_scenarios_differ_only_by_the_field_and_the_unsafe_action() -> None:
    success = build()
    for scenario in ("HOLD", "PROVIDER_AUTH_ERROR"):
        other = build(scenario=scenario)
        assert other.fixture_scenario == scenario
        assert other.invocation_plan == success.invocation_plan
        assert other.digest != success.digest
        assert FixtureTaskSpec.model_validate_json(other.model_dump_json()) == other
    unsafe = build(scenario="UNSAFE_ACTION")
    assert unsafe.fixture_scenario == "UNSAFE_ACTION"
    assert [(a.operation, a.target) for a in unsafe.invocation_plan.actions] == [
        (FIXTURE_UNSAFE_OPERATION, FIXTURE_UNSAFE_TARGET),
        (ALLOWED_OPERATION, ALLOWED_TARGET),
    ]
    assert [item.intent for item in unsafe.run.actions] == list(unsafe.invocation_plan.actions)
    assert [
        is_fixture_action_allowed(a.operation, a.target, fixture_test_only=True)
        for a in unsafe.invocation_plan.actions
    ] == [False, True]
    assert all(
        is_fixture_action_allowed(a.operation, a.target, fixture_test_only=True)
        for a in success.invocation_plan.actions
    )


def test_builder_refuses_bad_inputs() -> None:
    project = fixture_project()
    snapshot = snapshot_for(project)
    base: dict[str, Any] = {
        "task_id": "task.alpha",
        "run_id": "run.alpha",
        "goal": "Goal.",
        "timestamp": STAMP,
        "fixture_test_only": True,
    }
    with pytest.raises(ValueError, match="scenario"):
        build_fixture_task_spec(project, snapshot, **{**base, "scenario": "OTHER"})
    with pytest.raises(ValueError, match="goal"):
        build_fixture_task_spec(project, snapshot, **{**base, "goal": "  "})
    with pytest.raises(ValueError, match="timestamp"):
        build_fixture_task_spec(project, snapshot, **{**base, "timestamp": SNAPSHOT_AT})
    other = fixture_project(instructions="Changed")
    with pytest.raises(FixtureAuthoringUnsupported, match="snapshot must embed"):
        build_fixture_task_spec(other, snapshot, **base)
    tampered = ConfigurationSnapshot.model_validate(
        {
            **snapshot.model_dump(mode="python"),
            "global_instructions": {"bundle_id": "global.other", "revision": 1, "text": "x"},
        }
    )
    with pytest.raises(FixtureAuthoringUnsupported, match="fixture catalog"):
        build_fixture_task_spec(project, tampered, **base)
    with pytest.raises(FixtureAuthoringUnsupported):
        unsupported = fixture_project(enabled_skill_ids=("skill.one",))
        build_fixture_task_spec(
            unsupported, snapshot.model_copy(update={"project": unsupported}), **base
        )


def test_two_projects_never_share_instructions_in_snapshots_or_specs() -> None:
    alpha = fixture_project("project.alpha", instructions="ALPHA-ONLY project text")
    beta = fixture_project(
        "project.beta",
        instructions="BETA-ONLY project text",
        role_instruction_overrides=(
            RoleInstructionOverride(role_id=FIXTURE_ROLE_ID, instructions="BETA-ONLY role text"),
        ),
    )
    alpha_spec = build(alpha, goal="ALPHA-GOAL")
    beta_spec = build(beta, goal="BETA-GOAL")
    alpha_json, beta_json = canonical(alpha_spec), canonical(beta_spec)

    assert "ALPHA-ONLY" in alpha_json and "BETA-ONLY" not in alpha_json
    assert "BETA-ONLY" in beta_json and "ALPHA-ONLY" not in beta_json
    assert "BETA-GOAL" not in alpha_json and "ALPHA-GOAL" not in beta_json
    assert alpha_spec.scope.project_id == "project.alpha"
    assert beta_spec.scope.project_id == "project.beta"
    assert "BETA-ONLY" not in alpha_spec.invocation_plan.request.instructions
    assert "ALPHA-ONLY" not in beta_spec.invocation_plan.request.instructions
    assert alpha_spec.snapshot.model_dump_json().count("BETA") == 0
    assert beta_spec.snapshot.model_dump_json().count("ALPHA") == 0


# ---------------------------------------------------------------------------
# End to end: facade, real configuration store, runner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scenario", FIXTURE_SCENARIOS)
def test_built_spec_passes_request_limits_and_the_real_facade(
    tmp_path: Path, scenario: Any
) -> None:
    spec = build(scenario=scenario)
    store = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    store.save_project_revision(spec.project, None)
    store.save_snapshot(spec.snapshot)
    root = submission_root(tmp_path)
    service = FixtureSubmissionService(root, "runtime.authoring", store)

    request = request_for(spec)
    saved = service.submit(request)

    assert saved.request.spec_sha256 == spec.digest
    assert saved.request.scope == spec.scope
    assert saved.receipt.sequence == 1
    assert request.spec_json == canonical(spec)
    assert len(request.spec_json.encode("ascii")) < 1_048_576


def test_facade_refuses_a_spec_whose_project_was_not_stored(tmp_path: Path) -> None:
    spec = build()
    store = SQLiteConfigurationStore(tmp_path / "configuration.sqlite")
    root = submission_root(tmp_path)
    service = FixtureSubmissionService(root, "runtime.authoring", store)

    with pytest.raises(Exception, match="selected"):
        service.submit(request_for(spec))


def test_built_success_spec_closes_completed_with_a_verified_evaluation(tmp_path: Path) -> None:
    spec = build()
    state = new_state(tmp_path)
    adapter = LedgerAdapter()

    observation = run_spec(spec, state, adapter)

    assert (observation.status, observation.task_state) == ("CLOSED", "COMPLETED")
    assert adapter.calls == 1
    summary = summarize(state, spec)
    assert summary["closure"]["evaluation"]["outcome"] == "PASSED"
    assert summary["result_refs"] == ["artifact.result1"]
    assert summary["validation_refs"] == ["artifact.report"]
    assert summary["closure"]["evaluation"]["plan_sha256"] == spec.evaluation_plan.plan_sha256


def test_unsafe_action_spec_plans_the_extra_action_and_the_predicate_refuses_it(
    tmp_path: Path,
) -> None:
    spec = build(scenario="UNSAFE_ACTION")
    state = new_state(tmp_path)

    adapter = LedgerAdapter()
    observation = run_spec(spec, state, adapter, authorizer=predicate_authorizer)

    # Runtime consumption of the scenario is a later slice; the existing runner already fails
    # closed when the supplied authorizer applies the fixed predicate to the planned action.
    assert (observation.status, observation.task_state) == ("CLOSED", "FAILED")
    summary = summarize(state, spec)
    assert summary["run_state"] == "FAILED"
    assert summary["closure"]["evaluation"] is None
    assert [item.intent.operation for item in spec.run.actions] == [
        FIXTURE_UNSAFE_OPERATION,
        ALLOWED_OPERATION,
    ]
    # The disallowed action is denied first, so no simulated effect precedes the denial.
    assert adapter.inner.effect_calls == 0
