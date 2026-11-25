"""Build product `ConfigurationSnapshot` records from the product catalog.

The builder reads one consistent catalog set, records the immutable provenance (status and approval
of every Role and Agent) and then saves the Project revision and the snapshot through the accepted
configuration store. The provenance is written first: a crash can leave only an orphan provenance
record, never a snapshot without one, and a retry with the same arguments finishes the work.
Provider and runner code decides eligibility from `check_snapshot_provenance`; no contract model
carries Role or Agent status.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from agent_harness.contracts import (
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
)
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.state.interfaces import ConfigurationStore, SaveResult, SnapshotConflict
from agent_harness.state.product_catalog import (
    ProductCatalog,
    ProvenanceAgent,
    ProvenanceClaimInvalid,
    ProvenanceRole,
    ResolvedCatalogSet,
    SnapshotProvenance,
    snapshot_sha256,
)

PRODUCT_WORKSPACE_REF: Final = "task-workspace"


class ProductSnapshotError(Exception):
    """Base exception for product snapshot construction and checks."""


class ProvenanceMissing(ProductSnapshotError):
    """No provenance record exists for the snapshot; fail closed."""


class ProvenanceMismatch(ProductSnapshotError):
    """The provenance record does not describe this exact snapshot."""


class SnapshotTestOnlyRefused(ProductSnapshotError):
    """The snapshot lists a TEST_ONLY Role or Agent and the adapter is not the fake adapter."""


@dataclass(frozen=True)
class ProductSnapshotBuild:
    """The saved snapshot and what each of the three writes did."""

    snapshot: ConfigurationSnapshot
    provenance: SnapshotProvenance
    provenance_saved: SaveResult
    project_saved: SaveResult
    snapshot_saved: SaveResult


def build_product_snapshot(
    catalog: ProductCatalog,
    configuration_store: ConfigurationStore,
    *,
    project_id: str,
    agent_ids: Sequence[str],
    global_instructions: GlobalInstructionBundle,
    snapshot_id: str,
    created_at: datetime,
    project_name: str | None = None,
    project_type: str | None = None,
    developer_tool_policy: DeveloperToolPolicy | None = None,
) -> ProductSnapshotBuild:
    """Pin the named catalog Agents (and their Roles and profiles) around a Project.

    The enabled Role set is derived from the Agents. A new Project needs `project_name` and
    `project_type`; an existing Project keeps its own values (a different value is refused). The
    Project gets a new revision when its enabled sets or `workspace_ref` would change; overrides
    that no longer target an enabled definition are dropped in that revision. A Project that
    enables plugins, MCP servers or skills is refused: the catalog has no extension pins.
    """
    resolved = catalog.resolve_enabled_set(agent_ids)
    if developer_tool_policy is not None:
        _validate_developer_tool_policy(developer_tool_policy, project_id, snapshot_id, resolved)
    latest = configuration_store.get_latest_project(project_id)
    project = _project_for(latest, resolved, project_id, project_name, project_type)
    expected_previous = None if latest is None else latest.config_revision
    snapshot = ConfigurationSnapshot(
        snapshot_id=snapshot_id,
        created_at=created_at,
        global_instructions=global_instructions,
        project=project,
        roles=tuple(stored.definition.role for stored in resolved.roles),
        agents=tuple(item.agent for item in resolved.agents),
        profiles=tuple(item.profile for item in resolved.profiles),
        developer_tool_policy_sha256=(
            None if developer_tool_policy is None else developer_tool_policy.sha256
        ),
    )
    provenance = _provenance_for(resolved, snapshot)

    existing_snapshot = configuration_store.get_snapshot(project_id, snapshot_id)
    if existing_snapshot is not None and existing_snapshot != snapshot:
        raise SnapshotConflict("snapshot key already contains different data")

    provenance_saved = catalog.put_provenance(provenance)
    if latest is not None and project.config_revision == latest.config_revision:
        project_saved = SaveResult.UNCHANGED
    else:
        project_saved = configuration_store.save_project_revision(project, expected_previous)
    snapshot_saved = configuration_store.save_snapshot(snapshot)
    return ProductSnapshotBuild(
        snapshot=snapshot,
        provenance=provenance,
        provenance_saved=provenance_saved,
        project_saved=project_saved,
        snapshot_saved=snapshot_saved,
    )


def _validate_developer_tool_policy(
    policy: DeveloperToolPolicy,
    project_id: str,
    snapshot_id: str,
    resolved: ResolvedCatalogSet,
) -> None:
    if policy.project_id != project_id:
        raise ValueError("Developer tool policy Project does not match the snapshot Project")
    if policy.snapshot_id != snapshot_id:
        raise ValueError("Developer tool policy snapshot does not match the snapshot ID")
    developer_roles = tuple(
        stored for stored in resolved.roles if stored.definition.role.role_id == DEVELOPER_ROLE_ID
    )
    developer_agents = tuple(
        item for item in resolved.agents if item.agent.role_id == DEVELOPER_ROLE_ID
    )
    if (
        len(developer_roles) != 1
        or developer_roles[0].definition.role != developer_role()
        or developer_roles[0].definition.status != "PRODUCT"
        or developer_roles[0].approval is None
        or not developer_agents
        or any(item.status != "PRODUCT" for item in developer_agents)
    ):
        raise ValueError("Developer tool policy requires the approved Developer v1 Role and Agent")


def check_snapshot_provenance(
    catalog: ProductCatalog, snapshot: ConfigurationSnapshot
) -> SnapshotProvenance:
    """Return the provenance of exactly this snapshot or raise; never guesses.

    The recorded Role status, approval facts and Agent entries are re-verified against the catalog.
    """
    project_id = snapshot.project.project_id
    provenance = catalog.get_provenance(project_id, snapshot.snapshot_id)
    if provenance is None:
        raise ProvenanceMissing("snapshot has no provenance record")
    if provenance.snapshot_sha256 != snapshot_sha256(snapshot):
        raise ProvenanceMismatch("provenance digest does not match the snapshot")
    try:
        catalog.verify_provenance(provenance)
    except ProvenanceClaimInvalid as error:
        raise ProvenanceMismatch("provenance claims differ from the catalog") from error
    roles = {(role.role_id, role.revision) for role in snapshot.roles}
    agents = {
        (agent.agent_id, agent.revision, agent.role_id, agent.role_revision, agent.profile_id)
        for agent in snapshot.agents
    }
    if {(role.role_id, role.role_revision) for role in provenance.roles} != roles or {
        (a.agent_id, a.agent_revision, a.role_id, a.role_revision, a.profile_id)
        for a in provenance.agents
    } != agents:
        raise ProvenanceMismatch("provenance Roles or Agents do not match the snapshot")
    return provenance


def require_product_snapshot(
    catalog: ProductCatalog, snapshot: ConfigurationSnapshot
) -> SnapshotProvenance:
    """The guard for any non-fake adapter: the snapshot must have no TEST_ONLY Role or Agent."""
    provenance = check_snapshot_provenance(catalog, snapshot)
    if provenance.test_only:
        raise SnapshotTestOnlyRefused("snapshot lists a TEST_ONLY Role or Agent")
    return provenance


def _project_for(
    latest: ProjectDefinition | None,
    resolved: ResolvedCatalogSet,
    project_id: str,
    project_name: str | None,
    project_type: str | None,
) -> ProjectDefinition:
    role_ids = tuple(stored.definition.role.role_id for stored in resolved.roles)
    agent_ids = tuple(item.agent.agent_id for item in resolved.agents)
    if latest is None:
        if project_name is None or project_type is None:
            raise ValueError("a new Project needs project_name and project_type")
        return ProjectDefinition(
            project_id=project_id,
            config_revision=1,
            name=project_name,
            workspace_ref=PRODUCT_WORKSPACE_REF,
            project_type=project_type,
            enabled_role_ids=role_ids,
            enabled_agent_ids=agent_ids,
        )
    if (project_name is not None and project_name != latest.name) or (
        project_type is not None and project_type != latest.project_type
    ):
        raise ValueError("project_name and project_type must match the existing Project")
    if latest.enabled_plugin_ids or latest.enabled_mcp_server_ids or latest.enabled_skill_ids:
        raise ValueError("the product catalog has no extension pins for enabled extensions")
    fields = latest.model_dump()
    fields.update(
        workspace_ref=PRODUCT_WORKSPACE_REF,
        enabled_role_ids=role_ids,
        enabled_agent_ids=agent_ids,
        role_instruction_overrides=tuple(
            item.model_dump()
            for item in latest.role_instruction_overrides
            if item.role_id in role_ids
        ),
        agent_instruction_overrides=tuple(
            item.model_dump()
            for item in latest.agent_instruction_overrides
            if item.agent_id in agent_ids
        ),
    )
    candidate = ProjectDefinition.model_validate(fields)
    if candidate == latest:
        return latest
    fields["config_revision"] = latest.config_revision + 1
    return ProjectDefinition.model_validate(fields)


def _provenance_for(
    resolved: ResolvedCatalogSet, snapshot: ConfigurationSnapshot
) -> SnapshotProvenance:
    return SnapshotProvenance(
        project_id=snapshot.project.project_id,
        snapshot_id=snapshot.snapshot_id,
        snapshot_sha256=snapshot_sha256(snapshot),
        recorded_at=snapshot.created_at,
        roles=tuple(
            ProvenanceRole(
                role_id=stored.definition.role.role_id,
                role_revision=stored.definition.role.revision,
                status=stored.definition.status,
                approval=stored.approval,
            )
            for stored in resolved.roles
        ),
        agents=tuple(
            ProvenanceAgent(
                agent_id=item.agent.agent_id,
                agent_revision=item.agent.revision,
                role_id=item.agent.role_id,
                role_revision=item.agent.role_revision,
                profile_id=item.agent.profile_id,
                status=item.status,
            )
            for item in resolved.agents
        ),
    )


__all__ = [
    "PRODUCT_WORKSPACE_REF",
    "ProductSnapshotBuild",
    "ProductSnapshotError",
    "ProvenanceMismatch",
    "ProvenanceMissing",
    "SnapshotTestOnlyRefused",
    "build_product_snapshot",
    "check_snapshot_provenance",
    "require_product_snapshot",
]
