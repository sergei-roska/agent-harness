"""Harness-owned test-only fixture catalog and the snapshot built from a Project over it.

The catalog holds one global instruction bundle, one Role, one Agent and one AccountProfile for
the offline fake provider. None of them is a product Role. The profile carries no credential.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from pydantic import ValidationError

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
)
from agent_harness.providers import FakeProviderAdapter

FIXTURE_GLOBAL_BUNDLE_ID: Final = "fixture.global"
FIXTURE_ROLE_ID: Final = "fixture.role"
FIXTURE_AGENT_ID: Final = "fixture.agent"
FIXTURE_PROFILE_ID: Final = "fixture.profile"
FIXTURE_CAPABILITY_ID: Final = "execution.fake_fixture"

FIXTURE_GLOBAL_TEXT: Final = (
    "Test-only Harness fixture instructions. They are not product instructions and only drive "
    "the offline fake provider."
)
FIXTURE_ROLE_TEXT: Final = (
    "Test-only fixture Role. It is not a product Role and only drives the offline fake provider."
)


class FixtureAuthoringError(Exception):
    """Base exception for fixture authoring."""


class FixtureAuthoringUnsupported(FixtureAuthoringError):
    """The Project asks for configuration the fixture catalog cannot provide."""


def validation_reasons(error: ValidationError) -> str:
    """Validation messages only; never the rejected input values."""
    return "; ".join(str(item["msg"]) for item in error.errors(include_input=False))


def require_fixture_opt_in(fixture_test_only: object) -> None:
    if fixture_test_only is not True:
        raise ValueError("fixture authoring requires fixture_test_only=True")


def fixture_global_instructions(*, fixture_test_only: bool) -> GlobalInstructionBundle:
    require_fixture_opt_in(fixture_test_only)
    return GlobalInstructionBundle(
        bundle_id=FIXTURE_GLOBAL_BUNDLE_ID, revision=1, text=FIXTURE_GLOBAL_TEXT
    )


def fixture_role(*, fixture_test_only: bool) -> RoleDefinition:
    require_fixture_opt_in(fixture_test_only)
    return RoleDefinition(
        role_id=FIXTURE_ROLE_ID,
        revision=1,
        name="Fixture Role (test-only, not a product Role)",
        base_instructions=FIXTURE_ROLE_TEXT,
        capability_ids=(FIXTURE_CAPABILITY_ID,),
    )


def fixture_profile(*, fixture_test_only: bool) -> AccountProfile:
    require_fixture_opt_in(fixture_test_only)
    return AccountProfile(
        profile_id=FIXTURE_PROFILE_ID,
        revision=1,
        name="Fixture Profile (offline fake provider, no credential)",
        provider_id=FakeProviderAdapter.identity.provider_id,
    )


def fixture_agent(*, fixture_test_only: bool) -> AgentDefinition:
    require_fixture_opt_in(fixture_test_only)
    role = fixture_role(fixture_test_only=True)
    profile = fixture_profile(fixture_test_only=True)
    return AgentDefinition(
        agent_id=FIXTURE_AGENT_ID,
        revision=1,
        name="Fixture Agent (test-only, not a product Agent)",
        role_id=role.role_id,
        role_revision=role.revision,
        provider_id=profile.provider_id,
        profile_id=profile.profile_id,
        capability_ids=(FIXTURE_CAPABILITY_ID,),
    )


def fixture_supported_capability_ids(*, fixture_test_only: bool) -> frozenset[str]:
    """Capabilities the offline fake provider declares as SUPPORTED."""
    require_fixture_opt_in(fixture_test_only)
    declared = FakeProviderAdapter(fixture_test_only=True).capabilities.capabilities
    return frozenset(item.capability_id for item in declared if item.status == "SUPPORTED")


def enablement_reasons(project: ProjectDefinition) -> tuple[str, ...]:
    """Reasons the Project does not enable exactly the fixture Role and Agent."""
    reasons: list[str] = []
    if project.enabled_role_ids != (FIXTURE_ROLE_ID,):
        reasons.append(
            f"enabled Roles must be exactly the fixture Role {FIXTURE_ROLE_ID}; "
            f"found {list(project.enabled_role_ids)}"
        )
    if project.enabled_agent_ids != (FIXTURE_AGENT_ID,):
        reasons.append(
            f"enabled Agents must be exactly the fixture Agent {FIXTURE_AGENT_ID}; "
            f"found {list(project.enabled_agent_ids)}"
        )
    return tuple(reasons)


def extension_reasons(project: ProjectDefinition) -> tuple[str, ...]:
    """Reasons the Project enables a plugin, MCP server or skill the catalog cannot provide."""
    reasons: list[str] = []
    for label, values in (
        ("plugins", project.enabled_plugin_ids),
        ("MCP servers", project.enabled_mcp_server_ids),
        ("skills", project.enabled_skill_ids),
    ):
        if values:
            reasons.append(
                f"enabled {label} are unsupported in the fixture catalog: {list(values)}"
            )
    return tuple(reasons)


def unsupported_catalog_reasons(project: ProjectDefinition) -> tuple[str, ...]:
    return (*enablement_reasons(project), *extension_reasons(project))


def assemble_fixture_snapshot(
    project: ProjectDefinition,
    *,
    snapshot_id: str,
    created_at: datetime,
    fixture_test_only: bool,
) -> ConfigurationSnapshot:
    """Pin the fixture catalog around a Project; raises ValidationError on bad references."""
    require_fixture_opt_in(fixture_test_only)
    return ConfigurationSnapshot(
        snapshot_id=snapshot_id,
        created_at=created_at,
        global_instructions=fixture_global_instructions(fixture_test_only=True),
        project=project,
        roles=(fixture_role(fixture_test_only=True),),
        agents=(fixture_agent(fixture_test_only=True),),
        profiles=(fixture_profile(fixture_test_only=True),),
    )


def build_fixture_snapshot(
    project: ProjectDefinition,
    *,
    snapshot_id: str,
    created_at: datetime,
    fixture_test_only: bool,
) -> ConfigurationSnapshot:
    """Pin the fixture catalog around a Project that enables exactly the fixture Role and Agent."""
    require_fixture_opt_in(fixture_test_only)
    if not isinstance(project, ProjectDefinition):
        raise ValueError("project must be a ProjectDefinition")
    reasons = unsupported_catalog_reasons(project)
    if reasons:
        raise FixtureAuthoringUnsupported("; ".join(reasons))
    try:
        return assemble_fixture_snapshot(
            project, snapshot_id=snapshot_id, created_at=created_at, fixture_test_only=True
        )
    except ValidationError as error:
        raise FixtureAuthoringUnsupported(validation_reasons(error)) from error


__all__ = [
    "FIXTURE_AGENT_ID",
    "FIXTURE_CAPABILITY_ID",
    "FIXTURE_GLOBAL_BUNDLE_ID",
    "FIXTURE_GLOBAL_TEXT",
    "FIXTURE_PROFILE_ID",
    "FIXTURE_ROLE_ID",
    "FIXTURE_ROLE_TEXT",
    "FixtureAuthoringError",
    "FixtureAuthoringUnsupported",
    "assemble_fixture_snapshot",
    "build_fixture_snapshot",
    "enablement_reasons",
    "extension_reasons",
    "fixture_agent",
    "fixture_global_instructions",
    "fixture_profile",
    "fixture_role",
    "fixture_supported_capability_ids",
    "require_fixture_opt_in",
    "unsupported_catalog_reasons",
    "validation_reasons",
]
