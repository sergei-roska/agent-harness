"""Pure configuration definitions and effective snapshot contracts."""

from __future__ import annotations

from typing import Annotated, Literal, cast

from pydantic import (
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    StringConstraints,
    model_serializer,
    model_validator,
)

from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    InstructionText,
    Name,
    NonBlankText,
    OpaqueId,
    PositiveLimit,
    PositiveRevision,
    Priority,
    ReservePercent,
    require_unique,
)

AllocationStrategy = Literal["adaptive", "sequential", "role_based"]
ExtensionKind = Literal["plugin", "mcp_server", "skill"]
ContentHash = Annotated[
    str,
    StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$"),
]


class SecretReference(ContractModel):
    """Opaque reference components; this model stores no secret material."""

    namespace: OpaqueId
    key: OpaqueId


class AccountProfile(ContractModel):
    profile_id: OpaqueId
    revision: PositiveRevision
    name: Name
    provider_id: OpaqueId
    credential_ref: SecretReference | None = None
    shared_quota_id: OpaqueId | None = None


class RoleDefinition(ContractModel):
    role_id: OpaqueId
    revision: PositiveRevision
    name: Name
    base_instructions: InstructionText = ""
    capability_ids: tuple[OpaqueId, ...] = ()
    permission_ids: tuple[OpaqueId, ...] = ()

    @model_validator(mode="after")
    def validate_declarations(self) -> RoleDefinition:
        require_unique(self.capability_ids, "capability_ids")
        require_unique(self.permission_ids, "permission_ids")
        return self


class AgentDefinition(ContractModel):
    agent_id: OpaqueId
    revision: PositiveRevision
    name: Name
    role_id: OpaqueId
    role_revision: PositiveRevision
    provider_id: OpaqueId
    profile_id: OpaqueId
    instructions: InstructionText | None = None
    priority: Priority = 0
    max_concurrency: PositiveLimit = 1
    capability_ids: tuple[OpaqueId, ...] = ()
    permission_ids: tuple[OpaqueId, ...] = ()

    @model_validator(mode="after")
    def validate_declarations(self) -> AgentDefinition:
        require_unique(self.capability_ids, "capability_ids")
        require_unique(self.permission_ids, "permission_ids")
        return self


class ExecutionPolicy(ContractModel):
    allocation_strategy: AllocationStrategy = "adaptive"
    target_reserve_percent: ReservePercent = 25
    max_concurrency: PositiveLimit = 1


class RoleInstructionOverride(ContractModel):
    role_id: OpaqueId
    instructions: InstructionText


class AgentInstructionOverride(ContractModel):
    agent_id: OpaqueId
    instructions: InstructionText


class ProjectDefinition(ContractModel):
    project_id: OpaqueId
    config_revision: PositiveRevision
    name: Name
    workspace_ref: NonBlankText
    project_type: Name
    instructions: InstructionText = ""
    enabled_role_ids: tuple[OpaqueId, ...] = ()
    enabled_agent_ids: tuple[OpaqueId, ...] = ()
    enabled_plugin_ids: tuple[OpaqueId, ...] = ()
    enabled_mcp_server_ids: tuple[OpaqueId, ...] = ()
    enabled_skill_ids: tuple[OpaqueId, ...] = ()
    role_instruction_overrides: tuple[RoleInstructionOverride, ...] = ()
    agent_instruction_overrides: tuple[AgentInstructionOverride, ...] = ()
    execution_policy: ExecutionPolicy = Field(default_factory=ExecutionPolicy)

    @model_validator(mode="after")
    def validate_project_collections(self) -> ProjectDefinition:
        for label, values in (
            ("enabled_role_ids", self.enabled_role_ids),
            ("enabled_agent_ids", self.enabled_agent_ids),
            ("enabled_plugin_ids", self.enabled_plugin_ids),
            ("enabled_mcp_server_ids", self.enabled_mcp_server_ids),
            ("enabled_skill_ids", self.enabled_skill_ids),
        ):
            require_unique(values, label)

        role_override_ids = tuple(override.role_id for override in self.role_instruction_overrides)
        agent_override_ids = tuple(
            override.agent_id for override in self.agent_instruction_overrides
        )
        require_unique(role_override_ids, "role_instruction_overrides")
        require_unique(agent_override_ids, "agent_instruction_overrides")
        return self


class GlobalInstructionBundle(ContractModel):
    """Explicit Harness-owned global instructions embedded in a snapshot."""

    bundle_id: OpaqueId
    revision: PositiveRevision
    text: InstructionText


class ExtensionPin(ContractModel):
    kind: ExtensionKind
    extension_id: OpaqueId
    version: NonBlankText
    content_sha256: ContentHash


class ConfigurationSnapshot(ContractModel):
    snapshot_id: OpaqueId
    created_at: AwareUtcTimestamp
    global_instructions: GlobalInstructionBundle
    project: ProjectDefinition
    roles: tuple[RoleDefinition, ...] = ()
    agents: tuple[AgentDefinition, ...] = ()
    profiles: tuple[AccountProfile, ...] = ()
    extension_pins: tuple[ExtensionPin, ...] = ()
    developer_tool_policy_sha256: ContentHash | None = None

    @model_serializer(mode="wrap")
    # The absent return annotation preserves Pydantic's named serialization schema.
    def omit_absent_developer_tool_policy_sha256(  # type: ignore[no-untyped-def]
        self,
        handler: SerializerFunctionWrapHandler,
        _info: SerializationInfo,
    ):
        value = cast(dict[str, object], handler(self))
        if self.developer_tool_policy_sha256 is None:
            value.pop("developer_tool_policy_sha256", None)
        return value

    @model_validator(mode="after")
    def validate_snapshot_references(self) -> ConfigurationSnapshot:
        require_unique(tuple(role.role_id for role in self.roles), "roles")
        require_unique(tuple(agent.agent_id for agent in self.agents), "agents")
        require_unique(tuple(profile.profile_id for profile in self.profiles), "profiles")
        require_unique(
            tuple(f"{pin.kind}:{pin.extension_id}" for pin in self.extension_pins),
            "extension_pins",
        )

        roles_by_id = {role.role_id: role for role in self.roles}
        agents_by_id = {agent.agent_id: agent for agent in self.agents}
        profiles_by_id = {profile.profile_id: profile for profile in self.profiles}

        if set(roles_by_id) != set(self.project.enabled_role_ids):
            raise ValueError("snapshot roles must exactly match enabled_role_ids")
        if set(agents_by_id) != set(self.project.enabled_agent_ids):
            raise ValueError("snapshot agents must exactly match enabled_agent_ids")

        for agent in self.agents:
            role = roles_by_id.get(agent.role_id)
            if role is None or role.revision != agent.role_revision:
                raise ValueError("each Agent must reference an enabled Role at its exact revision")

            profile = profiles_by_id.get(agent.profile_id)
            if profile is None:
                raise ValueError("each Agent must reference a pinned AccountProfile")
            if profile.provider_id != agent.provider_id:
                raise ValueError("Agent and AccountProfile provider_id values must match")

        used_profile_ids = {agent.profile_id for agent in self.agents}
        if set(profiles_by_id) != used_profile_ids:
            raise ValueError("snapshot profiles must exactly match profiles used by Agents")

        role_override_ids = {
            override.role_id for override in self.project.role_instruction_overrides
        }
        if not role_override_ids.issubset(roles_by_id):
            raise ValueError("role instruction overrides must target enabled pinned Roles")

        agent_override_ids = {
            override.agent_id for override in self.project.agent_instruction_overrides
        }
        if not agent_override_ids.issubset(agents_by_id):
            raise ValueError("Agent instruction overrides must target enabled pinned Agents")

        expected_extensions = {
            ("plugin", extension_id) for extension_id in self.project.enabled_plugin_ids
        }
        expected_extensions.update(
            ("mcp_server", extension_id) for extension_id in self.project.enabled_mcp_server_ids
        )
        expected_extensions.update(
            ("skill", extension_id) for extension_id in self.project.enabled_skill_ids
        )
        actual_extensions = {(pin.kind, pin.extension_id) for pin in self.extension_pins}
        if actual_extensions != expected_extensions:
            raise ValueError("extension pins must exactly match enabled extension IDs")

        return self
