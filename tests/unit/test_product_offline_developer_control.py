from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from test_product_runtime_resource_factory import (
    PROJECTS,
    RUNTIME,
    _process_bound_start_inputs,
    _provider_runtime_config,
    _write_provider_runtime_config,
)

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
)
from agent_harness.contracts.snapshot_digest import snapshot_sha256
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.codex.developer import (
    DeveloperControlSettings,
    selected_developer_policy,
)
from agent_harness.providers.codex.runner import CodexRunnerSettings
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_generation import _offline_developer_control_settings
from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_resources import (
    ProductProviderRuntimeConfigurationLoader,
    ProductProviderRuntimePolicyGrantReader,
)
from agent_harness.runtime.product_startup import start_product_runtime
from agent_harness.state.product_catalog import (
    CatalogRole,
    LiveRestrictions,
    ProductCatalog,
    ProvenanceAgent,
    ProvenanceClaimInvalid,
    ProvenanceRole,
    RoleApproval,
    SnapshotProvenance,
    StoredRole,
)


class _CatalogStub:
    def get_role(self, _role_id: str, _revision: int) -> None:
        return None

    def get_live_restrictions(self, _role_id: str, _revision: int, _profile_id: str) -> None:
        return None


class _MemoryPolicyGrantReader:
    def __init__(self, *policies: DeveloperToolPolicy) -> None:
        self.digests = {
            (policy.project_id, policy.snapshot_id): policy.sha256 for policy in policies
        }

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        return self.digests.get((project_id, snapshot_id))


def test_private_offline_controls_require_explicit_current_policy_reader(tmp_path: Path) -> None:
    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id="project.offline",
        snapshot_id="snapshot.offline",
        files=WorkspaceFilePolicy(),
    )

    with pytest.raises(ValueError, match="explicit current grant reader"):
        ProductOfflineComposition(
            _developer_binding_root=binding_root,
            _developer_policies=(policy,),
        )


def test_developer_controls_are_explicit_and_exclusive_to_offline_composition(
    tmp_path: Path,
) -> None:
    catalog = cast(ProductCatalog, _CatalogStub())
    assert _offline_developer_control_settings(ProductOfflineComposition(), catalog) is None
    assert _offline_developer_control_settings(ProductLiveCodexComposition(), catalog) is None

    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id="project.offline",
        snapshot_id="snapshot.offline",
        files=WorkspaceFilePolicy(),
    )
    provider_settings_root = tmp_path / "provider-settings"
    provider_settings_root.mkdir(mode=0o700)
    provider_value = _provider_runtime_config()
    provider_settings = cast(dict[str, object], provider_value["settings"])
    provider_settings["developer_policies"] = [json.loads(policy.policy_json)]
    _write_provider_runtime_config(provider_settings_root, provider_value)
    provider_loader = ProductProviderRuntimeConfigurationLoader(provider_settings_root)
    provider_observation = provider_loader.load()
    grant_reader = ProductProviderRuntimePolicyGrantReader(provider_loader, provider_observation)
    composition = ProductOfflineComposition(
        _developer_binding_root=binding_root,
        _developer_policies=(policy,),
        _developer_grant_reader=grant_reader,
    )

    settings = _offline_developer_control_settings(composition, catalog)

    assert isinstance(settings, DeveloperControlSettings)
    assert settings.catalog is catalog
    assert settings.binding_root == binding_root
    assert settings.policies == (policy,)
    assert settings.policies[0].commands == ()
    assert settings.grant_reader.current_policy_sha256(policy.project_id, policy.snapshot_id) == (
        policy.sha256
    )
    assert settings.grant_reader.current_policy_sha256(policy.project_id, "snapshot.other") is None
    with settings.open_bindings() as bindings:
        assert bindings.root == binding_root
    assert tuple(binding_root.iterdir()) == ()


def test_private_offline_admission_accepts_only_the_exact_policy_pin(tmp_path: Path) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.offline",
        snapshot_id="snapshot.offline",
        files=WorkspaceFilePolicy(),
    )
    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    profile = AccountProfile(
        profile_id="profile.offline",
        revision=1,
        name="Offline Developer",
        provider_id="provider.codex",
    )
    agent = AgentDefinition(
        agent_id="agent.offline",
        revision=1,
        name="Developer",
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        provider_id=profile.provider_id,
        profile_id=profile.profile_id,
    )
    project = ProjectDefinition(
        project_id=policy.project_id,
        config_revision=1,
        name="Offline project",
        workspace_ref="task-workspace",
        project_type="test",
        enabled_role_ids=(DEVELOPER_ROLE_ID,),
        enabled_agent_ids=(agent.agent_id,),
    )
    approved_at = datetime(2026, 11, 25, tzinfo=UTC)
    approval = RoleApproval(
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        sequence=1,
        actor="offline-fact",
        approved_at=approved_at,
    )

    def snapshot(pin: str | None) -> ConfigurationSnapshot:
        return ConfigurationSnapshot(
            snapshot_id=policy.snapshot_id,
            created_at=approved_at,
            global_instructions=GlobalInstructionBundle(
                bundle_id="global.offline", revision=1, text="Offline instructions"
            ),
            project=project,
            roles=(developer_role(),),
            agents=(agent,),
            profiles=(profile,),
            developer_tool_policy_sha256=pin,
        )

    class CatalogFacts:
        def __init__(self) -> None:
            self.reads = 0
            self.current_approval = approval
            self.current_restriction_approval = approval
            self.agent_status = "PRODUCT"
            self.stored = StoredRole(
                definition=CatalogRole(role=developer_role(), status="PRODUCT"),
                approval=approval,
                approval_event_count=1,
            )
            self.restrictions = LiveRestrictions(
                role_id=DEVELOPER_ROLE_ID,
                role_revision=1,
                profile_id=profile.profile_id,
                profile_present=True,
                profile_enabled=True,
                allow_credit_use=False,
                role_present=True,
                role_status="PRODUCT",
                role_approval=approval,
                test_only_opt_in=False,
                permits_attempt=True,
                reasons=(),
            )
            pinned = snapshot(policy.sha256)
            self.provenance = SnapshotProvenance(
                project_id=policy.project_id,
                snapshot_id=policy.snapshot_id,
                snapshot_sha256=snapshot_sha256(pinned),
                recorded_at=approved_at,
                roles=(
                    ProvenanceRole(
                        role_id=DEVELOPER_ROLE_ID,
                        role_revision=1,
                        status="PRODUCT",
                        approval=approval,
                    ),
                ),
                agents=(
                    ProvenanceAgent(
                        agent_id=agent.agent_id,
                        agent_revision=agent.revision,
                        role_id=agent.role_id,
                        role_revision=agent.role_revision,
                        profile_id=agent.profile_id,
                        status="PRODUCT",
                    ),
                ),
            )

        def get_role(self, _role_id: str, _revision: int) -> StoredRole:
            self.reads += 1
            return self.stored.model_copy(
                update={
                    "approval": self.current_approval,
                    "approval_event_count": (
                        1 if self.current_approval is None else self.current_approval.sequence
                    ),
                }
            )

        def get_live_restrictions(
            self, _role_id: str, _revision: int, _profile_id: str
        ) -> LiveRestrictions:
            self.reads += 1
            return self.restrictions.model_copy(
                update={
                    "role_approval": self.current_restriction_approval,
                    "permits_attempt": self.current_restriction_approval is not None,
                }
            )

        def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
            provenance_key = (self.provenance.project_id, self.provenance.snapshot_id)
            if (project_id, snapshot_id) == provenance_key:
                return self.provenance
            return None

        def verify_provenance(self, provenance: SnapshotProvenance) -> None:
            if (
                provenance != self.provenance
                or provenance.roles[0].approval != approval
                or provenance.agents[0].status != self.agent_status
            ):
                raise ProvenanceClaimInvalid("synthetic snapshot provenance fact differs")

    catalog_facts = CatalogFacts()
    composition = ProductOfflineComposition(
        _developer_binding_root=binding_root,
        _developer_policies=(policy,),
        _developer_grant_reader=_MemoryPolicyGrantReader(policy),
    )
    settings = composition._developer_control_settings(cast(ProductCatalog, catalog_facts))
    assert settings is not None

    assert selected_developer_policy(settings, snapshot(None), agent, profile) is None
    assert catalog_facts.reads == 0
    assert selected_developer_policy(settings, snapshot("0" * 64), agent, profile) is None
    assert catalog_facts.reads == 0
    changed_snapshot = snapshot(policy.sha256).model_copy(
        update={"created_at": datetime(2026, 11, 26, tzinfo=UTC)}
    )
    assert selected_developer_policy(settings, changed_snapshot, agent, profile) is None
    assert catalog_facts.reads == 0
    reader = cast(_MemoryPolicyGrantReader, settings.grant_reader)
    reader.digests[(policy.project_id, policy.snapshot_id)] = "0" * 64
    assert selected_developer_policy(settings, snapshot(policy.sha256), agent, profile) is None
    assert catalog_facts.reads == 0
    reader.digests[(policy.project_id, policy.snapshot_id)] = policy.sha256
    assert selected_developer_policy(settings, snapshot(policy.sha256), agent, profile) == policy
    assert catalog_facts.reads == 2
    product_provenance = catalog_facts.provenance
    catalog_facts.provenance = catalog_facts.provenance.model_copy(
        update={
            "agents": (
                catalog_facts.provenance.agents[0].model_copy(update={"status": "TEST_ONLY"}),
            )
        }
    )
    catalog_facts.agent_status = "TEST_ONLY"
    assert selected_developer_policy(settings, snapshot(policy.sha256), agent, profile) is None
    assert catalog_facts.reads == 2
    catalog_facts.provenance = product_provenance
    catalog_facts.agent_status = "PRODUCT"
    later_approval = RoleApproval(
        role_id=DEVELOPER_ROLE_ID,
        role_revision=1,
        sequence=3,
        actor="offline.reapproved",
        approved_at=datetime(2026, 11, 26, tzinfo=UTC),
    )
    catalog_facts.current_restriction_approval = later_approval
    assert selected_developer_policy(settings, snapshot(policy.sha256), agent, profile) is None
    catalog_facts.current_restriction_approval = approval
    catalog_facts.current_approval = later_approval
    catalog_facts.current_restriction_approval = later_approval
    assert selected_developer_policy(settings, snapshot(policy.sha256), agent, profile) is None
    non_developer = agent.model_copy(update={"role_id": "role.other"})
    assert selected_developer_policy(settings, snapshot(None), non_developer, profile) is None
    assert tuple(binding_root.iterdir()) == ()


def test_startup_wires_offline_developer_controls_without_dispatch(tmp_path: Path) -> None:
    root, command, _provider_digest, _initial_launch_binding = _process_bound_start_inputs(tmp_path)
    binding_root = root / "developer-tool-bindings"
    binding_root.mkdir(mode=0o700)
    launch_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=command.command_id
    )
    snapshot_id = "snapshot.offline-developer-control"
    policy = DeveloperToolPolicy(
        project_id=PROJECTS[0],
        snapshot_id=snapshot_id,
        files=WorkspaceFilePolicy(),
    )
    offline_composition = ProductOfflineComposition(
        _developer_binding_root=binding_root,
        _developer_policies=(policy,),
        _developer_grant_reader=_MemoryPolicyGrantReader(policy),
    )

    generation = start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        expected_launch_binding=launch_binding,
        _offline_composition=offline_composition,
    )
    try:
        assert (
            _offline_developer_control_settings(
                ProductOfflineComposition(), generation.resources.catalog
            )
            is None
        )
        assert (
            _offline_developer_control_settings(
                ProductLiveCodexComposition(), generation.resources.catalog
            )
            is None
        )
        runner = cast(ProductRunner, generation.bindings[0].runner)
        factory = cast(Any, runner._adapter_factory)
        closure = factory.__closure__
        assert closure is not None
        closure_values = dict(
            zip(factory.__code__.co_freevars, (cell.cell_contents for cell in closure), strict=True)
        )
        codex_settings = closure_values["settings"]
        assert isinstance(codex_settings, CodexRunnerSettings)
        settings = codex_settings.developer_control
        assert settings is not None
        assert settings.catalog is generation.resources.catalog
        assert settings.binding_root == binding_root
        assert (
            settings.expected_binding_root_identity
            == generation.resources.developer_binding_root_identity
        )
        assert settings.policies == (policy,)
        assert tuple(binding_root.iterdir()) == ()
        assert offline_composition._retained_processes == {}
    finally:
        generation._owner_lock.close()
