"""Disposable product stores and fake app-server setup for Codex runner integration."""

from __future__ import annotations

import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from product_runner_support import NOW, PATH, make_repository

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    GlobalInstructionBundle,
    RoleDefinition,
)
from agent_harness.core.command_sandbox import CommandSpec
from agent_harness.core.developer_tools import DeveloperToolPolicy
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.core.workspaces import (
    ProjectRepositorySettings,
    WorkspaceManager,
    WorkspaceSettings,
)
from agent_harness.providers.base import ActionPolicyDecision
from agent_harness.providers.codex.client import ClientLimits
from agent_harness.providers.codex.developer import DeveloperControlSettings
from agent_harness.providers.codex.identity import PROVIDER_ID
from agent_harness.providers.codex.launch import ScopeSettings
from agent_harness.providers.codex.runner import CodexRunnerSettings, compose_codex_runner
from agent_harness.roles.developer import DEVELOPER_ROLE_ID, developer_role
from agent_harness.roles.reviewer_tester import reviewer_tester_role
from agent_harness.state import (
    SQLiteArtifactContentStore,
    SQLiteConfigurationStore,
    SQLiteExecutionStore,
    SQLiteProviderInvocationStore,
    SQLiteTaskStore,
)
from agent_harness.state.product_catalog import CatalogAgent, CatalogProfile, CatalogRole
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog

PROJECT = "project.codex-runner"
ROLE = "role.codex-runner"
AGENT = "agent.codex-runner"
FAKE_SERVER = Path(__file__).resolve().parents[1] / "codex_fake_app_server.py"


class _FixturePolicyGrantReader:
    def __init__(self, policies: tuple[DeveloperToolPolicy, ...]) -> None:
        self._digests = {
            (policy.project_id, policy.snapshot_id): policy.sha256 for policy in policies
        }

    def current_policy_sha256(self, project_id: str, snapshot_id: str) -> str | None:
        return self._digests.get((project_id, snapshot_id))


@dataclass
class CodexRunnerEnv:
    base: Path
    repository: Path
    state_root: Path
    profiles_root: Path
    profile_id: str
    catalog: SQLiteProductCatalog
    configuration_store: SQLiteConfigurationStore
    execution_store: SQLiteExecutionStore
    invocation_store: SQLiteProviderInvocationStore
    content_store: SQLiteArtifactContentStore
    task_store: SQLiteTaskStore
    workspaces: WorkspaceManager
    runner: ProductRunner
    snapshot: Any
    scenario_path: Path
    received_log: Path


def build_codex_env(
    tmp_path: Path,
    *,
    status: str = "PRODUCT",
    role_id: str = ROLE,
    role_revision: int = 1,
    role_name: str = "Codex developer",
    role_instructions: str = "",
    role_definition: RoleDefinition | None = None,
    developer_control_enabled: bool = False,
    developer_file_policy: WorkspaceFilePolicy | None = None,
    developer_commands: tuple[CommandSpec, ...] = (),
    dispatch_handoff: Any = None,
    dispatch_generation: str | None = None,
) -> CodexRunnerEnv:
    base = tmp_path / "codex-product"
    base.mkdir()
    repository = make_repository(base)
    state_root = base / "state"
    state_root.mkdir(mode=0o700)
    profiles_root = base / "profiles"
    profiles_root.mkdir(mode=0o700)
    from codex_credential_support import seed_eligible
    from scope_support import new_profile_id

    profile_id = new_profile_id()
    seed_eligible(profiles_root, profile_id)
    catalog = SQLiteProductCatalog(base / "catalog.sqlite", test_only_opt_in=True)
    role = role_definition or RoleDefinition(
        role_id=role_id,
        revision=role_revision,
        name=role_name,
        base_instructions=role_instructions,
    )
    role_id = role.role_id
    role_revision = role.revision
    catalog.put_role(CatalogRole(role=role, status=status), None)  # type: ignore[arg-type]
    if status == "PRODUCT":
        catalog.approve_role(role_id, role_revision, actor="user.owner", at=NOW, expected_events=0)
    profile = AccountProfile(
        profile_id=profile_id,
        revision=1,
        name="Disposable Codex profile",
        provider_id=PROVIDER_ID,
    )
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=profile,
            profiles_root_ref=str(profiles_root),
            enabled=True,
        ),
        None,
    )
    agent = AgentDefinition(
        agent_id=AGENT,
        revision=1,
        name="Codex developer",
        role_id=role_id,
        role_revision=role_revision,
        provider_id=PROVIDER_ID,
        profile_id=profile_id,
    )
    catalog.put_agent(CatalogAgent(agent=agent, status=status), None)  # type: ignore[arg-type]
    configuration_store = SQLiteConfigurationStore(base / "configuration.sqlite")
    snapshot_id = "snapshot.codex-runner"
    developer_policy = (
        DeveloperToolPolicy(
            project_id=PROJECT,
            snapshot_id=snapshot_id,
            files=developer_file_policy or WorkspaceFilePolicy(),
            commands=developer_commands,
        )
        if developer_control_enabled
        else None
    )
    snapshot_policy = (
        developer_policy if role_id == DEVELOPER_ROLE_ID and role == developer_role() else None
    )
    agent_ids = (AGENT,)
    if developer_policy is not None and role == reviewer_tester_role():
        developer = developer_role()
        developer_agent = agent.model_copy(
            update={
                "agent_id": "agent.developer",
                "role_id": developer.role_id,
                "role_revision": developer.revision,
            }
        )
        catalog.put_role(CatalogRole(role=developer, status="PRODUCT"), None)
        catalog.approve_role(
            developer.role_id, developer.revision, actor="user.owner", at=NOW, expected_events=0
        )
        catalog.put_agent(CatalogAgent(agent=developer_agent, status="PRODUCT"), None)
        agent_ids = (AGENT, developer_agent.agent_id)
        snapshot_policy = developer_policy
    snapshot_build = build_product_snapshot(
        catalog,
        configuration_store,
        project_id=PROJECT,
        agent_ids=agent_ids,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.codex-runner", revision=1, text="Keep changes focused."
        ),
        snapshot_id=snapshot_id,
        created_at=NOW,
        project_name="Codex runner test",
        project_type="software",
        developer_tool_policy=snapshot_policy,
    )
    execution_store = SQLiteExecutionStore(base / "execution.sqlite", configuration_store)
    invocation_store = SQLiteProviderInvocationStore(
        base / "invocations.sqlite", execution_store, format_version=3
    )
    content_store = SQLiteArtifactContentStore(base / "artifacts.sqlite")
    task_store = SQLiteTaskStore(
        base / "tasks.sqlite",
        configuration_store,
        execution_store,
        invocation_history=invocation_store,
        content_store=content_store,
    )
    workspaces = WorkspaceManager(
        state_root,
        ProjectRepositorySettings(PROJECT, repository, "main"),
        WorkspaceSettings(path=PATH),
    )
    scenario_path = base / "scenario.json"
    scenario_path.write_text("{}", encoding="utf-8")
    received_log = base / "received.jsonl"
    binary = base / "codex"
    binary.write_text(
        "#!/bin/sh\n"
        f'exec "{sys.executable}" -I "{FAKE_SERVER}" --scenario "{scenario_path}" '
        f'--log "{received_log}" "$@"\n',
        encoding="utf-8",
    )
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    developer_control = None
    if developer_control_enabled:
        assert developer_policy is not None
        bindings_root = state_root / "developer-bindings"
        bindings_root.mkdir(mode=0o700)
        developer_control = DeveloperControlSettings(
            catalog=catalog,
            binding_root=bindings_root,
            policies=(developer_policy,),
            grant_reader=_FixturePolicyGrantReader((developer_policy,)),
        )
    settings = CodexRunnerSettings(
        codex_binary=binary,
        profiles_root=profiles_root,
        path=PATH,
        scope=ScopeSettings(),
        client_limits=ClientLimits(
            default_call_timeout=5,
            handshake_timeout=5,
            server_request_timeout=5,
            close_grace=0.5,
            term_wait=0.5,
            kill_wait=3,
            exit_drain=0.1,
        ),
        developer_control=developer_control,
    )

    def current_profile(requested_profile_id: str) -> AccountProfile | None:
        record = catalog.get_profile(requested_profile_id)
        return None if record is None else record.profile

    composition = compose_codex_runner(settings, profile_lookup=current_profile)

    async def allow_action(intent: Any) -> ActionPolicyDecision:
        return ActionPolicyDecision(allowed=True, reason="disposable fake-server acceptance")

    runner = ProductRunner(
        state_root=state_root,
        project_id=PROJECT,
        role_id=role_id,
        configuration_store=configuration_store,
        execution_store=execution_store,
        invocation_store=invocation_store,
        content_store=content_store,
        task_store=task_store,
        catalog=catalog,
        workspaces=workspaces,
        adapter_factory=composition.adapter_factory,
        quota_observer=composition.observe_quota,
        candidate_admission=composition.candidate_admission,
        process_boundary=composition.process_boundary,
        settings=composition.runner_settings,
        authorizer=allow_action,
        dispatch_handoff=dispatch_handoff,
        dispatch_generation=dispatch_generation,
    )
    return CodexRunnerEnv(
        base=base,
        repository=repository,
        state_root=state_root,
        profiles_root=profiles_root,
        profile_id=profile_id,
        catalog=catalog,
        configuration_store=configuration_store,
        execution_store=execution_store,
        invocation_store=invocation_store,
        content_store=content_store,
        task_store=task_store,
        workspaces=workspaces,
        runner=runner,
        snapshot=snapshot_build.snapshot,
        scenario_path=scenario_path,
        received_log=received_log,
    )


def successful_approval_scenario() -> dict[str, Any]:
    return {
        "effective": {
            "sandbox": {
                "type": "workspaceWrite",
                "networkAccess": False,
                "excludeSlashTmp": True,
                "excludeTmpdirEnvVar": True,
            }
        },
        "turn": [
            {
                "op": "server_request",
                "id": "codex-approval",
                "method": "item/commandExecution/requestApproval",
                "params": {
                    "itemId": "cmd-codex",
                    "command": "write proof.txt",
                    "cwd": "{cwd}",
                    "kind": "command",
                    "reason": "Create the requested result file.",
                },
            },
            {
                "op": "await_reply",
                "id": "codex-approval",
                "write_on_accept": {"path": "proof.txt", "text": "accepted\n"},
            },
            {
                "op": "item",
                "phase": "completed",
                "item": {
                    "type": "commandExecution",
                    "id": "cmd-codex",
                    "command": "write proof.txt",
                    "cwd": "{cwd}",
                    "status": "completed",
                    "exitCode": 0,
                },
            },
            {
                "op": "item",
                "phase": "completed",
                "item": {"type": "agentMessage", "id": "msg-codex", "text": "Created proof.txt."},
            },
            {"op": "complete", "status": "completed"},
        ],
    }
