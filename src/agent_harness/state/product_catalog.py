"""Provider-neutral models, errors and the Protocol of the product catalog.

The catalog is the product-side source of account profiles, Role and Agent definitions with their
status and approval facts, per-Project repository settings and runner limits. It is separate from
the accepted configuration store: the snapshot builder (`core/product_snapshot.py`) reads it and
saves ordinary `ConfigurationSnapshot` records through the configuration store. Status and approval
facts live only here and in the immutable per-snapshot provenance record; no contract model
carries them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Final, Literal, Protocol

from pydantic import Field, StringConstraints, model_validator

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    RoleDefinition,
)
from agent_harness.contracts.common import (
    AwareUtcTimestamp,
    ContractModel,
    Name,
    NonBlankText,
    OpaqueId,
    PositiveRevision,
    require_unique,
)
from agent_harness.core.workspaces import ProjectRepositorySettings, WorkspaceInvalidInput
from agent_harness.state.interfaces import SaveResult, StorageError

DefinitionStatus = Literal["TEST_ONLY", "PRODUCT"]
ApprovalKind = Literal["APPROVED", "REVOKED"]
Sha256Hex = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]

DEFAULT_MAX_ATTEMPTS_PER_STEP: Final = 3
DEFAULT_MAX_STEPS_PER_RUN: Final = 4
DEFAULT_MAX_MODEL_TURNS_PER_TASK: Final = 8


class ProductCatalogConflict(StorageError):
    """A stale expected revision, nonconsecutive write or immutable-key reuse."""


class CatalogReferenceError(StorageError):
    """A write or read names a missing or inconsistent Role, Agent or profile."""


class CatalogEnablementRefused(StorageError):
    """Base class: a definition cannot be enabled for a real Task."""


class DefinitionTestOnlyRefused(CatalogEnablementRefused):
    """A TEST_ONLY Role or Agent without the catalog's explicit test opt-in."""


class RoleNotApproved(CatalogEnablementRefused):
    """A PRODUCT Role revision whose latest approval fact is not APPROVED."""


class ProfileNotEnabled(CatalogEnablementRefused):
    """An account profile whose catalog enabled flag is off."""


class ProvenanceClaimInvalid(StorageError):
    """A provenance record claims a status, approval or Agent the catalog does not hold."""


class RoleApprovalEvent(ContractModel):
    """One append-only approval fact for a Role revision."""

    role_id: OpaqueId
    role_revision: PositiveRevision
    sequence: PositiveRevision
    kind: ApprovalKind
    actor: Name
    at: AwareUtcTimestamp


class RoleApproval(ContractModel):
    """The effective approval of a Role revision: its latest event is APPROVED."""

    role_id: OpaqueId
    role_revision: PositiveRevision
    sequence: PositiveRevision
    actor: Name
    approved_at: AwareUtcTimestamp


class CatalogRole(ContractModel):
    """An immutable Role definition revision with its status."""

    role: RoleDefinition
    status: DefinitionStatus


class StoredRole(ContractModel):
    """A stored Role revision with its current approval fact."""

    definition: CatalogRole
    approval: RoleApproval | None = None
    approval_event_count: Annotated[int, Field(strict=True, ge=0)] = 0

    @model_validator(mode="after")
    def validate_approval(self) -> StoredRole:
        if self.approval is not None:
            role = self.definition.role
            if (
                self.definition.status != "PRODUCT"
                or self.approval.role_id != role.role_id
                or self.approval.role_revision != role.revision
                or self.approval.sequence > self.approval_event_count
            ):
                raise ValueError("approval must belong to an existing PRODUCT Role revision")
        return self


class CatalogAgent(ContractModel):
    """One Agent per Role revision and profile; the revision is the CAS revision."""

    agent: AgentDefinition
    status: DefinitionStatus


class CatalogProfile(ContractModel):
    """An account profile and its live settings.

    `profile.revision` versions the pinned definition and only moves forward; `settings_revision`
    is the CAS revision of the whole record. `enabled` and `allow_credit_use` are live
    restrictions re-read before each Attempt and are not part of any snapshot.
    """

    settings_revision: PositiveRevision
    profile: AccountProfile
    profiles_root_ref: NonBlankText
    enabled: bool
    allow_credit_use: bool = False
    account_id_sha256: Sha256Hex | None = None

    @model_validator(mode="after")
    def validate_root(self) -> CatalogProfile:
        root = Path(self.profiles_root_ref)
        if not root.is_absolute() or ".." in root.parts or "\x00" in self.profiles_root_ref:
            raise ValueError("profiles_root_ref must be an absolute path without '..'")
        return self


class ProjectRepositoryRecord(ContractModel):
    """Per-Project repository settings (M2-03c `ProjectRepositorySettings`)."""

    project_id: OpaqueId
    settings_revision: PositiveRevision
    repository_path: NonBlankText
    base_branch: NonBlankText

    @model_validator(mode="after")
    def validate_settings(self) -> ProjectRepositoryRecord:
        self.to_settings()
        return self

    def to_settings(self) -> ProjectRepositorySettings:
        try:
            return ProjectRepositorySettings(
                project_id=self.project_id,
                repository_path=Path(self.repository_path),
                base_branch=self.base_branch,
            )
        except WorkspaceInvalidInput as error:
            raise ValueError(str(error)) from error


class ProjectRunnerLimits(ContractModel):
    """Per-Project runner limits; `settings_revision` 0 means the defaults, never stored."""

    project_id: OpaqueId
    settings_revision: Annotated[int, Field(strict=True, ge=0)] = 0
    max_attempts_per_step: Annotated[int, Field(strict=True, ge=1, le=10)] = (
        DEFAULT_MAX_ATTEMPTS_PER_STEP
    )
    max_steps_per_run: Annotated[int, Field(strict=True, ge=1, le=10)] = DEFAULT_MAX_STEPS_PER_RUN
    max_model_turns_per_task: Annotated[int, Field(strict=True, ge=1, le=100)] = (
        DEFAULT_MAX_MODEL_TURNS_PER_TASK
    )


class LiveRestrictions(ContractModel):
    """Restrictions the runner re-reads from the catalog before each Attempt.

    `permits_attempt` is true only when the profile is enabled and the Role revision is either an
    approved PRODUCT revision or a TEST_ONLY revision in a catalog opened with the test opt-in.
    `allow_credit_use` is reported as stored; the runner decides what it gates.
    """

    role_id: OpaqueId
    role_revision: PositiveRevision
    profile_id: OpaqueId
    profile_present: bool
    profile_enabled: bool
    allow_credit_use: bool
    role_present: bool
    role_status: DefinitionStatus | None
    role_approval: RoleApproval | None
    test_only_opt_in: bool
    permits_attempt: bool
    reasons: tuple[str, ...]


class ProvenanceRole(ContractModel):
    role_id: OpaqueId
    role_revision: PositiveRevision
    status: DefinitionStatus
    approval: RoleApproval | None = None


class ProvenanceAgent(ContractModel):
    agent_id: OpaqueId
    agent_revision: PositiveRevision
    role_id: OpaqueId
    role_revision: PositiveRevision
    profile_id: OpaqueId
    status: DefinitionStatus


class SnapshotProvenance(ContractModel):
    """Immutable record of the Roles and Agents (status, approval) behind one snapshot."""

    project_id: OpaqueId
    snapshot_id: OpaqueId
    snapshot_sha256: Sha256Hex
    recorded_at: AwareUtcTimestamp
    roles: tuple[ProvenanceRole, ...]
    agents: tuple[ProvenanceAgent, ...]

    @model_validator(mode="after")
    def validate_entries(self) -> SnapshotProvenance:
        require_unique(tuple(role.role_id for role in self.roles), "roles")
        require_unique(tuple(agent.agent_id for agent in self.agents), "agents")
        revisions = {role.role_id: role.role_revision for role in self.roles}
        for role in self.roles:
            if role.status == "PRODUCT" and role.approval is None:
                raise ValueError("a PRODUCT Role needs its approval fact")
            if role.status == "TEST_ONLY" and role.approval is not None:
                raise ValueError("a TEST_ONLY Role has no approval")
            if role.approval is not None and (
                role.approval.role_id != role.role_id
                or role.approval.role_revision != role.role_revision
            ):
                raise ValueError("approval does not belong to its Role revision")
        for agent in self.agents:
            if revisions.get(agent.role_id) != agent.role_revision:
                raise ValueError("each Agent must reference a listed Role at its exact revision")
        return self

    @property
    def test_only(self) -> bool:
        """True when any listed Role or Agent is TEST_ONLY."""
        return any(role.status == "TEST_ONLY" for role in self.roles) or any(
            agent.status == "TEST_ONLY" for agent in self.agents
        )


def snapshot_sha256(snapshot: ConfigurationSnapshot) -> str:
    """Digest binding a provenance record to the exact snapshot content."""
    return hashlib.sha256(snapshot.model_dump_json().encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ResolvedCatalogSet:
    """A consistent read of the enablable Agents with their Roles and profiles."""

    roles: tuple[StoredRole, ...]
    agents: tuple[CatalogAgent, ...]
    profiles: tuple[CatalogProfile, ...]


class ProductCatalog(Protocol):
    """Synchronous product catalog persistence."""

    @property
    def test_only_opt_in(self) -> bool: ...

    def put_profile(
        self, record: CatalogProfile, expected_settings_revision: int | None
    ) -> SaveResult: ...

    def get_profile(self, profile_id: str) -> CatalogProfile | None: ...

    def list_profiles(self) -> tuple[CatalogProfile, ...]: ...

    def put_role(self, role: CatalogRole, expected_previous_revision: int | None) -> SaveResult: ...

    def get_role(self, role_id: str, revision: int) -> StoredRole | None: ...

    def list_roles(self) -> tuple[StoredRole, ...]: ...

    def approve_role(
        self, role_id: str, role_revision: int, *, actor: str, at: datetime, expected_events: int
    ) -> RoleApprovalEvent: ...

    def revoke_role_approval(
        self, role_id: str, role_revision: int, *, actor: str, at: datetime, expected_events: int
    ) -> RoleApprovalEvent: ...

    def put_agent(
        self, agent: CatalogAgent, expected_previous_revision: int | None
    ) -> SaveResult: ...

    def get_agent(self, agent_id: str) -> CatalogAgent | None: ...

    def list_agents(self) -> tuple[CatalogAgent, ...]: ...

    def put_repository(
        self, record: ProjectRepositoryRecord, expected_settings_revision: int | None
    ) -> SaveResult: ...

    def get_repository(self, project_id: str) -> ProjectRepositoryRecord | None: ...

    def put_limits(
        self, record: ProjectRunnerLimits, expected_settings_revision: int | None
    ) -> SaveResult: ...

    def get_limits(self, project_id: str) -> ProjectRunnerLimits: ...

    def resolve_enabled_set(self, agent_ids: Sequence[str]) -> ResolvedCatalogSet: ...

    def get_live_restrictions(
        self, role_id: str, role_revision: int, profile_id: str
    ) -> LiveRestrictions: ...

    def put_provenance(self, provenance: SnapshotProvenance) -> SaveResult: ...

    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None: ...

    def verify_provenance(self, provenance: SnapshotProvenance) -> None: ...


__all__ = [
    "DEFAULT_MAX_ATTEMPTS_PER_STEP",
    "DEFAULT_MAX_MODEL_TURNS_PER_TASK",
    "DEFAULT_MAX_STEPS_PER_RUN",
    "ApprovalKind",
    "CatalogAgent",
    "CatalogEnablementRefused",
    "CatalogProfile",
    "CatalogReferenceError",
    "CatalogRole",
    "DefinitionStatus",
    "DefinitionTestOnlyRefused",
    "LiveRestrictions",
    "ProductCatalog",
    "ProductCatalogConflict",
    "ProfileNotEnabled",
    "ProjectRepositoryRecord",
    "ProjectRunnerLimits",
    "ProvenanceAgent",
    "ProvenanceClaimInvalid",
    "ProvenanceRole",
    "ResolvedCatalogSet",
    "RoleApproval",
    "RoleApprovalEvent",
    "RoleNotApproved",
    "SnapshotProvenance",
    "StoredRole",
    "snapshot_sha256",
]
