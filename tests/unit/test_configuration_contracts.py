from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from agent_harness.contracts import (
    AgentDefinition,
    ConfigurationSnapshot,
    ExecutionPolicy,
    RoleDefinition,
)


def snapshot_payload() -> dict[str, Any]:
    return {
        "snapshot_id": "snapshot.fixture",
        "created_at": "2026-10-23T15:00:00+03:00",
        "global_instructions": {
            "bundle_id": "global.default",
            "revision": 2,
            "text": "Harness-owned global instructions: \u03c0.",
        },
        "project": {
            "project_id": "project.fixture",
            "config_revision": 4,
            "name": "Configuration fixture",
            "workspace_ref": "workspace:fixture",
            "project_type": "game project",
            "instructions": "Project instructions: \u00e9.",
            "enabled_role_ids": ["role.fixture"],
            "enabled_agent_ids": ["agent.fixture"],
            "enabled_plugin_ids": ["plugin.fixture"],
            "enabled_mcp_server_ids": ["mcp.fixture"],
            "enabled_skill_ids": ["skill.fixture"],
            "role_instruction_overrides": [
                {"role_id": "role.fixture", "instructions": "Role override."}
            ],
            "agent_instruction_overrides": [
                {"agent_id": "agent.fixture", "instructions": "Agent override."}
            ],
        },
        "roles": [
            {
                "role_id": "role.fixture",
                "revision": 3,
                "name": "Test-only role fixture",
                "base_instructions": "Fixture instructions: \u03c0.",
                "capability_ids": ["capability.read"],
                "permission_ids": ["permission.inspect"],
            }
        ],
        "agents": [
            {
                "agent_id": "agent.fixture",
                "revision": 1,
                "name": "Test-only agent fixture",
                "role_id": "role.fixture",
                "role_revision": 3,
                "provider_id": "provider.fixture",
                "profile_id": "profile.fixture",
                "max_concurrency": 1,
            }
        ],
        "profiles": [
            {
                "profile_id": "profile.fixture",
                "revision": 2,
                "name": "Test-only profile fixture",
                "provider_id": "provider.fixture",
                "credential_ref": {"namespace": "harness.test", "key": "fixture"},
                "shared_quota_id": "quota.shared-fixture",
            }
        ],
        "extension_pins": [
            {
                "kind": "plugin",
                "extension_id": "plugin.fixture",
                "version": "0.1.0",
                "content_sha256": "a" * 64,
            },
            {
                "kind": "mcp_server",
                "extension_id": "mcp.fixture",
                "version": "1.2.0",
                "content_sha256": "b" * 64,
            },
            {
                "kind": "skill",
                "extension_id": "skill.fixture",
                "version": "2.0.0",
                "content_sha256": "c" * 64,
            },
        ],
    }


def make_snapshot(**changes: Any) -> ConfigurationSnapshot:
    payload = snapshot_payload()
    payload.update(changes)
    return ConfigurationSnapshot.model_validate(payload)


def empty_draft_payload() -> dict[str, Any]:
    payload = snapshot_payload()
    project = payload["project"]
    project["enabled_role_ids"] = []
    project["enabled_agent_ids"] = []
    project["enabled_plugin_ids"] = []
    project["enabled_mcp_server_ids"] = []
    project["enabled_skill_ids"] = []
    project["role_instruction_overrides"] = []
    project["agent_instruction_overrides"] = []
    payload["roles"] = []
    payload["agents"] = []
    payload["profiles"] = []
    payload["extension_pins"] = []
    return payload


def test_valid_configuration_json_round_trip_preserves_unicode_and_normalizes_time() -> None:
    snapshot = make_snapshot()

    assert snapshot.created_at == datetime(2026, 10, 23, 12, tzinfo=UTC)
    assert "\u03c0" in snapshot.global_instructions.text
    assert "\u00e9" in snapshot.project.instructions

    restored = ConfigurationSnapshot.model_validate_json(snapshot.model_dump_json())
    assert restored == snapshot
    assert restored.created_at.tzinfo == UTC


def test_empty_configuration_draft_is_valid_with_conservative_policy_defaults() -> None:
    snapshot = ConfigurationSnapshot.model_validate(empty_draft_payload())

    assert snapshot.roles == ()
    assert snapshot.agents == ()
    assert snapshot.profiles == ()
    assert snapshot.extension_pins == ()
    assert snapshot.project.execution_policy == ExecutionPolicy(
        allocation_strategy="adaptive",
        target_reserve_percent=25,
        max_concurrency=1,
    )


def test_agents_may_share_one_pinned_profile() -> None:
    payload = snapshot_payload()
    payload["project"]["enabled_agent_ids"].append("agent.second")
    second_agent = deepcopy(payload["agents"][0])
    second_agent.update(agent_id="agent.second", name="Second fixture agent")
    payload["agents"].append(second_agent)

    snapshot = ConfigurationSnapshot.model_validate(payload)

    assert tuple(agent.profile_id for agent in snapshot.agents) == (
        "profile.fixture",
        "profile.fixture",
    )
    assert len(snapshot.profiles) == 1


def test_profile_credentials_may_be_unconfigured_in_a_draft() -> None:
    payload = snapshot_payload()
    del payload["profiles"][0]["credential_ref"]

    snapshot = ConfigurationSnapshot.model_validate(payload)

    assert snapshot.profiles[0].credential_ref is None


def test_schema_version_rejects_coercible_values_and_unknown_versions() -> None:
    for invalid_version in (True, 1.0, "1", 2):
        payload = snapshot_payload()
        payload["schema_version"] = invalid_version
        with pytest.raises(ValidationError):
            ConfigurationSnapshot.model_validate(payload)

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate_json('{"schema_version": true}')


@pytest.mark.parametrize("value", (True, 1.0, "1"))
def test_revisions_and_execution_limits_reject_scalar_coercion(value: object) -> None:
    role = snapshot_payload()["roles"][0]
    role["revision"] = value
    with pytest.raises(ValidationError):
        RoleDefinition.model_validate(role)

    agent = snapshot_payload()["agents"][0]
    agent["max_concurrency"] = value
    with pytest.raises(ValidationError):
        AgentDefinition.model_validate(agent)

    policy = {"target_reserve_percent": value}
    with pytest.raises(ValidationError):
        ExecutionPolicy.model_validate(policy)


@pytest.mark.parametrize(
    "value",
    (
        1_798_156_800,
        1_798_156_800.0,
        datetime(2026, 10, 23, 12),
        "2026-10-23T12:00:00",
        "0001-01-01T00:00:00+14:00",
        "9999-12-31T23:59:59-14:00",
    ),
)
def test_snapshot_rejects_numeric_and_naive_timestamps(value: object) -> None:
    payload = snapshot_payload()
    payload["created_at"] = value

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate(payload)


def test_snapshot_detaches_lists_and_nested_models_are_immutable() -> None:
    payload = snapshot_payload()
    enabled_agents = payload["project"]["enabled_agent_ids"]
    snapshot = ConfigurationSnapshot.model_validate(payload)

    enabled_agents.append("agent.later")
    payload["project"]["execution_policy"] = {"max_concurrency": 8}

    assert snapshot.project.enabled_agent_ids == ("agent.fixture",)
    assert snapshot.project.execution_policy.max_concurrency == 1
    assert isinstance(snapshot.roles, tuple)
    payload["global_instructions"]["text"] = "Changed source data."
    assert snapshot.global_instructions.text == "Harness-owned global instructions: \u03c0."
    with pytest.raises(ValidationError):
        setattr(snapshot.project.execution_policy, "max_concurrency", 8)
    with pytest.raises(ValidationError):
        setattr(snapshot.project, "enabled_agent_ids", ("agent.later",))


@pytest.mark.parametrize(
    "mutate",
    (
        lambda payload: payload.update(unexpected="value"),
        lambda payload: payload["project"].update(unexpected="value"),
        lambda payload: payload["global_instructions"].update(unexpected="value"),
    ),
)
def test_unknown_fields_are_rejected_at_each_contract_level(mutate: Any) -> None:
    payload = snapshot_payload()
    mutate(payload)

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate(payload)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda payload: payload["roles"].append(deepcopy(payload["roles"][0])),
        lambda payload: payload["agents"].append(deepcopy(payload["agents"][0])),
        lambda payload: payload["profiles"].append(deepcopy(payload["profiles"][0])),
        lambda payload: payload["extension_pins"].append(deepcopy(payload["extension_pins"][0])),
    ),
)
def test_duplicate_definition_and_extension_ids_are_rejected(mutate: Any) -> None:
    payload = snapshot_payload()
    mutate(payload)

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate(payload)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda payload: payload["agents"][0].update(role_id="role.missing"),
        lambda payload: payload["agents"][0].update(role_revision=2),
        lambda payload: payload["agents"][0].update(profile_id="profile.missing"),
        lambda payload: payload["profiles"][0].update(provider_id="provider.other"),
        lambda payload: payload["roles"].append(
            {"role_id": "role.extra", "revision": 1, "name": "Extra fixture"}
        ),
        lambda payload: payload["agents"].append(
            {
                **deepcopy(payload["agents"][0]),
                "agent_id": "agent.extra",
                "name": "Extra fixture",
            }
        ),
        lambda payload: payload["profiles"].append(
            {
                "profile_id": "profile.extra",
                "revision": 1,
                "name": "Extra fixture",
                "provider_id": "provider.fixture",
            }
        ),
    ),
)
def test_definition_and_profile_cross_references_must_be_exact(mutate: Any) -> None:
    payload = snapshot_payload()
    mutate(payload)

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate(payload)


@pytest.mark.parametrize(
    "mutate",
    (
        lambda payload: payload["project"].update(
            role_instruction_overrides=[{"role_id": "role.missing", "instructions": "Dangling."}]
        ),
        lambda payload: payload["project"].update(
            role_instruction_overrides=[
                {"role_id": "role.fixture", "instructions": "First."},
                {"role_id": "role.fixture", "instructions": "Second."},
            ]
        ),
        lambda payload: payload["project"].update(
            agent_instruction_overrides=[{"agent_id": "agent.missing", "instructions": "Dangling."}]
        ),
        lambda payload: payload["extension_pins"].pop(),
        lambda payload: payload["extension_pins"][0].update(content_sha256="bad"),
    ),
)
def test_overrides_and_extension_pins_must_be_complete_and_resolvable(
    mutate: Any,
) -> None:
    payload = snapshot_payload()
    mutate(payload)

    with pytest.raises(ValidationError):
        ConfigurationSnapshot.model_validate(payload)


def test_machine_schema_exposes_versioned_snapshot_and_global_instructions() -> None:
    schema = ConfigurationSnapshot.model_json_schema()
    serialization_schema = ConfigurationSnapshot.model_json_schema(mode="serialization")

    assert schema["properties"]["schema_version"]["const"] == 1
    assert "global_instructions" in schema["properties"]
    assert serialization_schema["type"] == "object"
    assert "global_instructions" in serialization_schema["properties"]
    assert "developer_tool_policy_sha256" in serialization_schema["properties"]
    assert "schema_version" in schema["$defs"]["GlobalInstructionBundle"]["properties"]
    assert "revision" in schema["$defs"]["GlobalInstructionBundle"]["properties"]
