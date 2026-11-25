from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from test_product_runtime_resource_factory import (
    PROJECTS,
    RUNTIME,
    _process_bound_start_inputs,
    _provider_runtime_config,
    _valid_root,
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
from agent_harness.core.developer_tools import DeveloperToolPolicy, current_policy_granted
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import AdapterContext, CandidateAdmission
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.providers.codex import runner as codex_runner
from agent_harness.providers.codex.adapter import (
    CodexAdapterSettings,
    CodexRoleEnforcementUnavailableError,
)
from agent_harness.providers.codex.developer import (
    DeveloperControlSettings,
    selected_developer_policy,
)
from agent_harness.providers.codex.runner import CodexRunnerSettings, compose_codex_runner
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.runtime import product_generation
from agent_harness.runtime.product_control import ProductRuntimeCommandService
from agent_harness.runtime.product_generation import (
    ProductRuntimeGeneration,
    ProductRuntimeGenerationError,
    _offline_developer_control_settings,
)
from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_resources import (
    ProductProviderRuntimeConfigurationLoader,
    ProductProviderRuntimePolicyGrantReader,
    ProductResourcePathError,
    ProductRuntimeResourceFactory,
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


class _ApprovedDeveloperFacts:
    """Synthetic read-only catalog facts for one approved, exactly pinned Developer snapshot."""

    def __init__(
        self,
        *,
        policy: DeveloperToolPolicy,
        project: ProjectDefinition,
        agent: AgentDefinition,
        profile: AccountProfile,
        approval: RoleApproval,
        approved_at: datetime,
    ) -> None:
        self.policy = policy
        self.project = project
        self.agent = agent
        self.profile = profile
        self.approval = approval
        self.approved_at = approved_at
        self.reads = 0
        self.current_approval: RoleApproval | None = approval
        self.current_restriction_approval: RoleApproval | None = approval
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
        pinned = self.snapshot(policy.sha256)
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

    def snapshot(self, pin: str | None) -> ConfigurationSnapshot:
        return ConfigurationSnapshot(
            snapshot_id=self.policy.snapshot_id,
            created_at=self.approved_at,
            global_instructions=GlobalInstructionBundle(
                bundle_id="global.offline", revision=1, text="Offline instructions"
            ),
            project=self.project,
            roles=(developer_role(),),
            agents=(self.agent,),
            profiles=(self.profile,),
            developer_tool_policy_sha256=pin,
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
            or provenance.roles[0].approval != self.approval
            or provenance.agents[0].status != self.agent_status
        ):
            raise ProvenanceClaimInvalid("synthetic snapshot provenance fact differs")


def _approved_developer_facts(
    policy: DeveloperToolPolicy,
) -> tuple[_ApprovedDeveloperFacts, AgentDefinition, AccountProfile]:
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
    facts = _ApprovedDeveloperFacts(
        policy=policy,
        project=project,
        agent=agent,
        profile=profile,
        approval=approval,
        approved_at=approved_at,
    )
    return facts, agent, profile


def _live_developer_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ProductRuntimeGeneration, Path, DeveloperToolPolicy, Path]:
    """Start the pinned live composition with fake binary and manager ports; no process runs."""
    root, command, _provider_digest, _initial_binding = _process_bound_start_inputs(tmp_path)
    binding_root = root / "developer-tool-bindings"
    binding_root.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id=PROJECTS[0],
        snapshot_id="snapshot.live-developer-control",
        files=WorkspaceFilePolicy(),
    )
    provider_value = json.loads((root / "product-provider-runtime.json").read_text("ascii"))
    cast(dict[str, object], provider_value["settings"])["developer_policies"] = [
        json.loads(policy.policy_json)
    ]
    _write_provider_runtime_config(root, cast(dict[str, object], provider_value))
    launch_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=command.command_id
    )
    # The pinned release path and the real systemd manager are not present in tests; the fake
    # binary and the offline manager capture stand in for them, and no process is spawned.
    monkeypatch.setattr(
        ProductLiveCodexComposition, "validate_binary", staticmethod(lambda _binary: None)
    )
    manager_capture = ProductOfflineComposition().capture_manager
    monkeypatch.setattr(product_generation, "prelaunch_manager_root", manager_capture)
    monkeypatch.setitem(
        cast(Any, ProductRuntimeGeneration._prepare_process_bound_owner).__func__.__kwdefaults__,
        "_manager_capture",
        manager_capture,
    )
    generation = start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        expected_launch_binding=launch_binding,
        _offline_composition=ProductLiveCodexComposition(),
    )
    return generation, binding_root, policy, root


def _codex_runner_settings(generation: ProductRuntimeGeneration) -> CodexRunnerSettings:
    runner = cast(ProductRunner, generation.bindings[0].runner)
    factory = cast(Any, runner._adapter_factory)
    closure = factory.__closure__
    assert closure is not None
    closure_values = dict(
        zip(factory.__code__.co_freevars, (cell.cell_contents for cell in closure), strict=True)
    )
    settings = closure_values["settings"]
    assert isinstance(settings, CodexRunnerSettings)
    return settings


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


def test_resource_backed_controls_return_none_without_policy_or_ledger(tmp_path: Path) -> None:
    policy = DeveloperToolPolicy(
        project_id=PROJECTS[0],
        snapshot_id="snapshot.resource",
        files=WorkspaceFilePolicy(),
    )

    legacy_root = tmp_path / "legacy"
    legacy_root.mkdir()
    root_without_ledger = _valid_root(legacy_root)
    value = _provider_runtime_config()
    cast(dict[str, object], value["settings"])["developer_policies"] = [
        json.loads(policy.policy_json)
    ]
    digest = _write_provider_runtime_config(root_without_ledger, value)
    legacy_resources = ProductRuntimeResourceFactory(
        root_without_ledger,
        RUNTIME,
        expected_provider_runtime_digest=digest,
    ).open_existing()
    opted_in = ProductOfflineComposition(_use_product_resource_developer_controls=True)

    assert (
        _offline_developer_control_settings(opted_in, legacy_resources.catalog, legacy_resources)
        is None
    )
    assert not legacy_resources.paths.developer_tool_bindings.exists()

    empty_root_parent = tmp_path / "empty-policy"
    empty_root_parent.mkdir()
    root_without_policy = _valid_root(empty_root_parent)
    value = _provider_runtime_config()
    digest = _write_provider_runtime_config(root_without_policy, value)
    (root_without_policy / "developer-tool-bindings").mkdir(mode=0o700)
    empty_resources = ProductRuntimeResourceFactory(
        root_without_policy,
        RUNTIME,
        expected_provider_runtime_digest=digest,
    ).open_existing()

    assert (
        _offline_developer_control_settings(opted_in, empty_resources.catalog, empty_resources)
        is None
    )


def test_resource_backed_controls_reject_replaced_and_revoked_settings(tmp_path: Path) -> None:
    parent = tmp_path / "state-root"
    parent.mkdir()
    root = _valid_root(parent)
    ledger = root / "developer-tool-bindings"
    ledger.mkdir(mode=0o700)
    policy = DeveloperToolPolicy(
        project_id=PROJECTS[0],
        snapshot_id="snapshot.resource",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
    )
    value = _provider_runtime_config()
    cast(dict[str, object], value["settings"])["developer_policies"] = [
        json.loads(policy.policy_json)
    ]
    digest = _write_provider_runtime_config(root, value)
    resources = ProductRuntimeResourceFactory(
        root,
        RUNTIME,
        expected_provider_runtime_digest=digest,
    ).open_existing()
    opted_in = ProductOfflineComposition(_use_product_resource_developer_controls=True)
    settings = _offline_developer_control_settings(opted_in, resources.catalog, resources)

    assert isinstance(settings, DeveloperControlSettings)
    assert settings.grant_reader.current_policy_sha256(policy.project_id, policy.snapshot_id) == (
        policy.sha256
    )
    revoked = _provider_runtime_config()
    _write_provider_runtime_config(root, revoked)
    assert not current_policy_granted(settings.grant_reader, policy)
    with pytest.raises(ProductRuntimeGenerationError, match="settings or ledger pin changed"):
        _offline_developer_control_settings(opted_in, resources.catalog, resources)


def test_private_offline_admission_accepts_only_the_exact_policy_pin(tmp_path: Path) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.offline",
        snapshot_id="snapshot.offline",
        files=WorkspaceFilePolicy(),
    )
    binding_root = tmp_path / "developer-bindings"
    binding_root.mkdir(mode=0o700)
    catalog_facts, agent, profile = _approved_developer_facts(policy)
    approval = catalog_facts.approval
    snapshot = catalog_facts.snapshot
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
    unbound_policy = DeveloperToolPolicy(
        project_id="project.unbound",
        snapshot_id="snapshot.unbound",
        files=WorkspaceFilePolicy(),
    )
    provider_value = json.loads((root / "product-provider-runtime.json").read_text("ascii"))
    provider_settings = cast(dict[str, object], provider_value["settings"])
    provider_settings["developer_policies"] = [
        json.loads(policy.policy_json),
        json.loads(unbound_policy.policy_json),
    ]
    _write_provider_runtime_config(root, cast(dict[str, object], provider_value))
    launch_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=command.command_id
    )
    offline_composition = ProductOfflineComposition(_use_product_resource_developer_controls=True)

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
        assert (
            settings.grant_reader.current_policy_sha256(policy.project_id, policy.snapshot_id)
            == policy.sha256
        )
        assert (
            settings.grant_reader.current_policy_sha256(
                unbound_policy.project_id, unbound_policy.snapshot_id
            )
            is None
        )
        assert tuple(binding_root.iterdir()) == ()
        assert offline_composition._retained_processes == {}
    finally:
        generation._owner_lock.close()


def test_live_codex_startup_wires_pinned_developer_controls_from_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    generation, binding_root, policy, _root = _live_developer_generation(tmp_path, monkeypatch)
    try:
        settings = _codex_runner_settings(generation).developer_control
        assert isinstance(settings, DeveloperControlSettings)
        assert settings.catalog is generation.resources.catalog
        assert settings.binding_root == binding_root
        assert (
            settings.expected_binding_root_identity
            == generation.resources.developer_binding_root_identity
        )
        assert settings.policies == (policy,)
        assert (
            settings.grant_reader.current_policy_sha256(policy.project_id, policy.snapshot_id)
            == policy.sha256
        )
        # The live catalog has no approved Developer: an unpinned and a pinned candidate are
        # both refused by the existing checks, and no ledger entry or adapter is created.
        runner = cast(Any, generation.bindings[0].runner)
        facts, agent, profile = _approved_developer_facts(policy)
        with pytest.raises(CodexRoleEnforcementUnavailableError):
            runner._candidate_admission(facts.snapshot(None), agent, profile)
        with pytest.raises(CodexRoleEnforcementUnavailableError):
            runner._candidate_admission(facts.snapshot(policy.sha256), agent, profile)
        assert tuple(binding_root.iterdir()) == ()
    finally:
        generation._owner_lock.close()


@dataclass(frozen=True)
class _AdmittedLiveDeveloper:
    generation: ProductRuntimeGeneration
    binding_root: Path
    provider_config: Path
    policy: DeveloperToolPolicy
    facts: _ApprovedDeveloperFacts
    agent: AgentDefinition
    profile: AccountProfile
    pinned: ConfigurationSnapshot
    approved: DeveloperControlSettings
    admission: CandidateAdmission
    built: list[CodexAdapterSettings]


def _admit_approved_live_developer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> _AdmittedLiveDeveloper:
    """Admit one approved, exactly pinned live Developer up to the fake adapter constructor."""
    generation, binding_root, policy, root = _live_developer_generation(tmp_path, monkeypatch)
    codex = _codex_runner_settings(generation)
    live_control = codex.developer_control
    assert live_control is not None
    # Only the catalog facts are synthetic; the policy, binding root and grant reader are the
    # live-derived settings, and the existing admission and factory code runs unchanged.
    facts, agent, profile = _approved_developer_facts(policy)
    approved = replace(live_control, catalog=cast(ProductCatalog, facts))
    composition = compose_codex_runner(
        replace(codex, developer_control=approved),
        profile_lookup=lambda _profile_id: profile,
    )
    pinned = facts.snapshot(policy.sha256)
    built: list[CodexAdapterSettings] = []

    def recording_adapter(adapter_settings: CodexAdapterSettings) -> object:
        built.append(adapter_settings)
        return object()

    monkeypatch.setattr(codex_runner, "CodexAppServerAdapter", recording_adapter)
    composition.candidate_admission(pinned, agent, profile)
    composition.adapter_factory(
        AdapterContext(
            task_key=cast(Any, None),
            agent=agent,
            profile=profile,
            workspace_resolver=lambda _ref: binding_root,
            snapshot=pinned,
        )
    )
    assert len(built) == 1
    assert built[0].developer_control is approved
    return _AdmittedLiveDeveloper(
        generation=generation,
        binding_root=binding_root,
        provider_config=root / "product-provider-runtime.json",
        policy=policy,
        facts=facts,
        agent=agent,
        profile=profile,
        pinned=pinned,
        approved=approved,
        admission=composition.candidate_admission,
        built=built,
    )


def test_live_codex_refuses_pinned_developer_after_settings_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admitted = _admit_approved_live_developer(tmp_path, monkeypatch)
    try:
        # Changed provider settings: the pinned digest is no longer granted.
        provider_value = json.loads(admitted.provider_config.read_text("ascii"))
        cast(dict[str, object], provider_value["settings"])["developer_policies"] = []
        _write_provider_runtime_config(
            admitted.provider_config.parent, cast(dict[str, object], provider_value)
        )
        with pytest.raises(CodexRoleEnforcementUnavailableError):
            admitted.admission(admitted.pinned, admitted.agent, admitted.profile)
        assert len(admitted.built) == 1
    finally:
        admitted.generation._owner_lock.close()


def test_live_codex_refuses_pinned_developer_after_ledger_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admitted = _admit_approved_live_developer(tmp_path, monkeypatch)
    try:
        # Replaced ledger directory: the live grant reader fails on the fixed identity first.
        admitted.binding_root.rmdir()
        admitted.binding_root.mkdir(mode=0o700)
        with pytest.raises(ProductResourcePathError):
            admitted.approved.grant_reader.current_policy_sha256(
                admitted.policy.project_id, admitted.policy.snapshot_id
            )
        with pytest.raises(CodexRoleEnforcementUnavailableError):
            admitted.admission(admitted.pinned, admitted.agent, admitted.profile)
        assert len(admitted.built) == 1
    finally:
        admitted.generation._owner_lock.close()
