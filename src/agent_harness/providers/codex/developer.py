"""Explicit inputs and source checks for the mediated Developer Codex path."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    RoleDefinition,
)
from agent_harness.core.developer_tools import (
    DeveloperPolicyGrantReader,
    DeveloperToolPolicy,
    current_policy_granted,
)
from agent_harness.core.product_snapshot import require_product_snapshot
from agent_harness.roles.developer import DEVELOPER_REVISION, DEVELOPER_ROLE_ID, developer_role
from agent_harness.roles.reviewer_tester import (
    REVIEWER_TESTER_REVISION,
    REVIEWER_TESTER_ROLE_ID,
    reviewer_tester_role,
)
from agent_harness.state.developer_tool_bindings import DeveloperToolBindings
from agent_harness.state.product_catalog import ProductCatalog


@dataclass(frozen=True, slots=True)
class DeveloperControlSettings:
    """Explicit catalog, retained-binding location, and exact Project/snapshot policies."""

    catalog: ProductCatalog
    binding_root: Path
    policies: tuple[DeveloperToolPolicy, ...]
    grant_reader: DeveloperPolicyGrantReader
    expected_binding_root_identity: tuple[int, int, int, int] | None = None

    def __post_init__(self) -> None:
        if not callable(getattr(self.catalog, "get_role", None)) or not callable(
            getattr(self.catalog, "get_live_restrictions", None)
        ):
            raise TypeError("catalog must provide Role and live restriction reads")
        if not callable(getattr(self.grant_reader, "current_policy_sha256", None)):
            raise TypeError("grant_reader must provide synchronous current policy digest reads")
        if not isinstance(self.binding_root, Path) or not self.binding_root.is_absolute():
            raise ValueError("binding_root must be an explicit absolute Path")
        if not isinstance(self.policies, tuple) or any(
            not isinstance(policy, DeveloperToolPolicy) for policy in self.policies
        ):
            raise TypeError("policies must be an immutable tuple of DeveloperToolPolicy values")
        if self.expected_binding_root_identity is not None and (
            not isinstance(self.expected_binding_root_identity, tuple)
            or len(self.expected_binding_root_identity) != 4
            or any(
                type(value) is not int or value < 0 for value in self.expected_binding_root_identity
            )
            or self.expected_binding_root_identity[3] != 0o700
        ):
            raise ValueError("expected binding root identity is invalid")
        keys = tuple((policy.project_id, policy.snapshot_id) for policy in self.policies)
        if len(keys) != len(set(keys)):
            raise ValueError("Developer policies must be unique per Project and snapshot")

    def policy_for(self, project_id: str, snapshot_id: str) -> DeveloperToolPolicy | None:
        return next(
            (
                policy
                for policy in self.policies
                if policy.project_id == project_id and policy.snapshot_id == snapshot_id
            ),
            None,
        )

    def open_bindings(self) -> DeveloperToolBindings:
        """Open the explicit retained binding root only when a Developer Attempt starts."""
        return DeveloperToolBindings(
            self.binding_root,
            expected_identity=self.expected_binding_root_identity,
        )


def selected_developer_policy(
    settings: DeveloperControlSettings,
    snapshot: ConfigurationSnapshot,
    agent: AgentDefinition,
    profile: AccountProfile,
) -> DeveloperToolPolicy | None:
    """Return the policy only for the approved source Role and a current catalog approval."""
    if agent.role_id != DEVELOPER_ROLE_ID or agent.role_revision != DEVELOPER_REVISION:
        return None
    return _selected_policy(settings, snapshot, agent, profile, developer_role())


def selected_reviewer_policy(
    settings: DeveloperControlSettings,
    snapshot: ConfigurationSnapshot,
    agent: AgentDefinition,
    profile: AccountProfile,
) -> DeveloperToolPolicy | None:
    """Return the policy only for the approved Reviewer/Tester and its current grant."""
    if agent.role_id != REVIEWER_TESTER_ROLE_ID or agent.role_revision != REVIEWER_TESTER_REVISION:
        return None
    return _selected_policy(settings, snapshot, agent, profile, reviewer_tester_role())


def _selected_policy(
    settings: DeveloperControlSettings,
    snapshot: ConfigurationSnapshot,
    agent: AgentDefinition,
    profile: AccountProfile,
    expected_role: RoleDefinition,
) -> DeveloperToolPolicy | None:
    role = next((item for item in snapshot.roles if item.role_id == agent.role_id), None)
    if role != expected_role or profile.profile_id != agent.profile_id:
        return None
    policy = settings.policy_for(snapshot.project.project_id, snapshot.snapshot_id)
    if (
        policy is None
        or snapshot.developer_tool_policy_sha256 != policy.sha256
        or not current_policy_granted(settings.grant_reader, policy)
    ):
        return None
    try:
        provenance = require_product_snapshot(settings.catalog, snapshot)
        provenance_role = next(
            (
                item
                for item in provenance.roles
                if item.role_id == agent.role_id and item.role_revision == agent.role_revision
            ),
            None,
        )
        if (
            provenance_role is None
            or provenance_role.status != "PRODUCT"
            or provenance_role.approval is None
        ):
            return None
        pinned_approval = provenance_role.approval
        stored = settings.catalog.get_role(agent.role_id, agent.role_revision)
        restrictions = settings.catalog.get_live_restrictions(
            agent.role_id, agent.role_revision, profile.profile_id
        )
    except Exception:
        return None
    if (
        stored is None
        or stored.definition.role != expected_role
        or stored.definition.status != "PRODUCT"
        or stored.approval != pinned_approval
        or not restrictions.permits_attempt
        or restrictions.role_status != "PRODUCT"
        or restrictions.role_approval != pinned_approval
        or restrictions.profile_id != profile.profile_id
        or not restrictions.profile_present
        or not restrictions.profile_enabled
    ):
        return None
    if not current_policy_granted(settings.grant_reader, policy):
        return None
    return policy


__all__ = ["DeveloperControlSettings", "selected_developer_policy", "selected_reviewer_policy"]
